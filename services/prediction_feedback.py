"""
Prediction Feedback Service
Captures pre-GW prediction snapshots, scores them against actuals,
and provides dashboard queries for accuracy analysis.

Follows subscription_service.py pattern (psycopg2 direct, singleton).
"""
import os
import time
from datetime import timezone
import psycopg2
import psycopg2.extras
from psycopg2 import sql as pgsql
from typing import Dict, List, Optional
import logging

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

POSITIONS_MAP = {1: 'GKP', 2: 'DEF', 3: 'MID', 4: 'FWD'}

# Default multipliers and bounds per FDR bracket
FDR_DEFAULTS = {
    'easy':   {'default': 1.3,  'min': 1.0, 'max': 1.6},
    'medium': {'default': 1.0,  'min': 0.7, 'max': 1.3},
    'hard':   {'default': 0.75, 'min': 0.5, 'max': 1.0},
}

# Default multipliers and bounds per price tier.
# Premium default set to 0.92 to immediately reflect observed +1.10 bias
# rather than starting at 1.0 and waiting many GWs for learning to catch up.
PRICE_TIER_DEFAULTS = {
    'premium': {'default': 0.92, 'min': 0.70, 'max': 1.05},
    'mid':     {'default': 1.00, 'min': 0.85, 'max': 1.15},
    'budget':  {'default': 1.00, 'min': 0.85, 'max': 1.15},
}

# Module-level cache for dynamic multipliers (avoids per-player DB calls)
_multiplier_cache: Dict[str, float] = {}
_multiplier_cache_time: float = 0
_price_tier_cache: Dict[str, float] = {}
_price_tier_cache_time: float = 0
_CACHE_TTL = 300  # 5 minutes


def _fdr_bracket(fdr: int) -> str:
    """Map FDR int to bracket name."""
    if fdr <= 2:
        return 'easy'
    elif fdr == 3:
        return 'medium'
    else:
        return 'hard'


def _load_multiplier_cache():
    """Refresh the module-level multiplier cache from DB."""
    global _multiplier_cache, _multiplier_cache_time
    try:
        from scripts.utils.infer_season import infer_season
        season = infer_season()
        database_url = os.getenv("DATABASE_URL")
        if not database_url:
            return
        conn = psycopg2.connect(database_url, sslmode='require')
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT fdr_bracket, multiplier FROM fdr_multipliers WHERE season = %s",
                (season,)
            )
            _multiplier_cache = {row[0]: float(row[1]) for row in cursor.fetchall()}
            _multiplier_cache_time = time.time()
        finally:
            conn.close()
    except Exception as e:
        logger.debug(f"Could not load multiplier cache: {e}")


def get_fdr_multiplier(fdr: int) -> float:
    """Get the current FDR multiplier (dynamic from DB, fallback to default)."""
    global _multiplier_cache_time
    if time.time() - _multiplier_cache_time > _CACHE_TTL:
        _load_multiplier_cache()
    bracket = _fdr_bracket(fdr)
    return _multiplier_cache.get(bracket, FDR_DEFAULTS[bracket]['default'])


def _fdr_multiplier(fdr: int) -> float:
    """Delegates to get_fdr_multiplier for backward compat."""
    return get_fdr_multiplier(fdr)


def _price_tier(price: float) -> str:
    if price < 6.0:
        return 'budget'
    elif price <= 9.0:
        return 'mid'
    else:
        return 'premium'


def _load_price_tier_cache():
    """Refresh the price tier multiplier cache from DB."""
    global _price_tier_cache, _price_tier_cache_time
    try:
        from scripts.utils.infer_season import infer_season
        season = infer_season()
        database_url = os.getenv("DATABASE_URL")
        if not database_url:
            return
        conn = psycopg2.connect(database_url, sslmode='require')
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT price_tier, multiplier FROM price_tier_multipliers WHERE season = %s",
                (season,)
            )
            _price_tier_cache = {row[0]: float(row[1]) for row in cursor.fetchall()}
            _price_tier_cache_time = time.time()
        finally:
            conn.close()
    except Exception as e:
        logger.debug(f"Could not load price tier cache: {e}")


def get_price_tier_multiplier(price: float) -> float:
    """Get the current price tier multiplier (dynamic from DB, fallback to default)."""
    global _price_tier_cache_time
    if time.time() - _price_tier_cache_time > _CACHE_TTL:
        _load_price_tier_cache()
    tier = _price_tier(price)
    return _price_tier_cache.get(tier, PRICE_TIER_DEFAULTS[tier]['default'])


def snapshot_xp(form: float, price: float, fdrs: List[int],
                fdr_mult=None, price_mult=None) -> Optional[float]:
    """The PPG x FDR x price-tier prediction for one player in one GW.

    Shared by the live pre-deadline capture and the GW2-7 reconstruction
    (scripts/reconstruct_predictions.py), which passes the multipliers that
    were in force at the time. Returns None when the model makes no
    prediction: form <= 0, or no fixture this GW.
    """
    if form <= 0 or not fdrs:
        return None
    fdr_mult = fdr_mult or _fdr_multiplier
    price_mult = price_mult or get_price_tier_multiplier
    pt = price_mult(price)
    total = sum(form * fdr_mult(fdr) * pt for fdr in fdrs)
    if len(fdrs) > 1:
        # DGW fatigue: scale the summed total rather than overwriting it
        games = len(fdrs)
        total *= (1 + (games - 1) * 0.85) / games
    return total


class PredictionFeedbackService:

    def __init__(self):
        self.database_url = os.getenv("DATABASE_URL")
        if not self.database_url:
            raise ValueError("DATABASE_URL not found in environment")

    def get_connection(self):
        return psycopg2.connect(self.database_url, sslmode='require')

    def execute_query(self, query: str, params: tuple = None) -> List[Dict]:
        conn = self.get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(query, params or ())
            if cursor.description:
                columns = [desc[0] for desc in cursor.description]
                return [dict(zip(columns, row)) for row in cursor.fetchall()]
            return []
        finally:
            conn.close()

    def execute_write(self, query: str, params: tuple = None) -> Optional[int]:
        conn = self.get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(query, params or ())
            conn.commit()
            try:
                return cursor.fetchone()[0] if cursor.description else None
            except Exception:
                return None
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # SNAPSHOT: capture predictions before a gameweek
    # ------------------------------------------------------------------
    def capture_predictions_snapshot(self, gameweek: int, season: str) -> int:
        """
        Fetch bootstrap + fixtures, calculate PPG x FDR predicted points
        for every player, insert into prediction_snapshots.
        Returns number of rows inserted.
        """
        from scripts.fpl_api_client import FPLAPIClient
        client = FPLAPIClient()

        bootstrap = client.get_bootstrap_static()
        if not bootstrap:
            raise RuntimeError("Failed to fetch bootstrap data")

        fixtures = client.get_fixtures_by_gameweek(gameweek)
        if not fixtures:
            logger.warning(f"No fixtures found for GW{gameweek}")
            fixtures = []

        # Build team -> list of fixture difficulties for this GW
        # Each team can have 1+ fixtures (DGW)
        team_fixtures = {}  # team_id -> [{difficulty, fixture_count}]
        for fix in fixtures:
            # Home team faces away team's difficulty? No — FPL provides
            # team_h_difficulty and team_a_difficulty directly
            h_team = fix.get('team_h')
            a_team = fix.get('team_a')
            h_diff = fix.get('team_h_difficulty', 3)
            a_diff = fix.get('team_a_difficulty', 3)

            if h_team:
                team_fixtures.setdefault(h_team, []).append(h_diff)
            if a_team:
                team_fixtures.setdefault(a_team, []).append(a_diff)

        players = bootstrap.get('elements', [])
        rows = []

        for player in players:
            form = float(player.get('form', 0) or 0)
            player_fixtures = team_fixtures.get(player.get('team'), [])
            price = float(player.get('now_cost', 0)) / 10.0
            predicted_total = snapshot_xp(form, price, player_fixtures)
            if predicted_total is None:
                continue

            position = POSITIONS_MAP.get(player.get('element_type'), '???')
            primary_fdr = player_fixtures[0]
            rows.append((
                season, gameweek, player['id'], player.get('web_name', ''),
                position, round(predicted_total, 2), form, price,
                primary_fdr, _fdr_multiplier(primary_fdr), len(player_fixtures) > 1,
                'ppg_x_fdr', player.get('chance_of_playing_next_round'),
            ))

        if not rows:
            logger.warning(f"No predictions generated for GW{gameweek}")
            return 0

        conn = self.get_connection()
        try:
            cursor = conn.cursor()
            psycopg2.extras.execute_values(
                cursor,
                """INSERT INTO prediction_snapshots
                   (season, gameweek, player_id, player_name, position,
                    predicted_points, form_value, price, next_fixture_fdr,
                    fdr_multiplier, is_dgw, prediction_method, chance_of_playing)
                   VALUES %s
                   ON CONFLICT (season, gameweek, player_id, prediction_method)
                   DO UPDATE SET
                     predicted_points = EXCLUDED.predicted_points,
                     form_value = EXCLUDED.form_value,
                     price = EXCLUDED.price,
                     next_fixture_fdr = EXCLUDED.next_fixture_fdr,
                     fdr_multiplier = EXCLUDED.fdr_multiplier,
                     is_dgw = EXCLUDED.is_dgw,
                     chance_of_playing = EXCLUDED.chance_of_playing,
                     created_at = NOW()
                """,
                rows
            )
            conn.commit()
            count = len(rows)
            logger.info(f"Captured {count} prediction snapshots for GW{gameweek}")
            return count
        finally:
            conn.close()

    def capture_method_rows(self, gameweek: int, season: str, method: str,
                            preds: Dict[int, float], bootstrap: dict,
                            gw_fixtures: List[dict]) -> int:
        """Upsert a challenger model's predictions (docs/model_decisions.md D3)
        with the same per-player context columns the live capture stores."""
        team_fdrs = {}
        for fix in gw_fixtures:
            team_fdrs.setdefault(fix.get('team_h'), []).append(fix.get('team_h_difficulty', 3))
            team_fdrs.setdefault(fix.get('team_a'), []).append(fix.get('team_a_difficulty', 3))
        rows = []
        for player in bootstrap.get('elements', []):
            xp = preds.get(player['id'])
            fdrs = team_fdrs.get(player.get('team'), [])
            if xp is None:
                continue
            rows.append((
                season, gameweek, player['id'], player.get('web_name', ''),
                POSITIONS_MAP.get(player.get('element_type'), '???'), round(float(xp), 2),
                float(player.get('form', 0) or 0), float(player.get('now_cost', 0)) / 10.0,
                fdrs[0] if fdrs else None, None, len(fdrs) > 1,
                method, player.get('chance_of_playing_next_round'),
            ))
        if not rows:
            return 0
        conn = self.get_connection()
        try:
            cursor = conn.cursor()
            psycopg2.extras.execute_values(
                cursor,
                """INSERT INTO prediction_snapshots
                   (season, gameweek, player_id, player_name, position,
                    predicted_points, form_value, price, next_fixture_fdr,
                    fdr_multiplier, is_dgw, prediction_method, chance_of_playing)
                   VALUES %s
                   ON CONFLICT (season, gameweek, player_id, prediction_method)
                   DO UPDATE SET
                     predicted_points = EXCLUDED.predicted_points,
                     form_value = EXCLUDED.form_value,
                     price = EXCLUDED.price,
                     next_fixture_fdr = EXCLUDED.next_fixture_fdr,
                     is_dgw = EXCLUDED.is_dgw,
                     chance_of_playing = EXCLUDED.chance_of_playing,
                     created_at = NOW()
                """,
                rows
            )
            conn.commit()
            logger.info(f"Captured {len(rows)} {method} predictions for GW{gameweek}")
            return len(rows)
        finally:
            conn.close()

    def refresh_chance(self, gameweek: int, season: str, method: str, bootstrap: dict) -> int:
        """Update a captured method's chance_of_playing from fresh bootstrap,
        without recomputing (or re-dating) its predictions."""
        values = [(p['id'], p.get('chance_of_playing_next_round'))
                  for p in bootstrap.get('elements', [])]
        if not values:
            return 0
        conn = self.get_connection()
        try:
            cursor = conn.cursor()
            query = pgsql.SQL(
                """UPDATE prediction_snapshots ps SET chance_of_playing = v.chance::smallint
                   FROM (VALUES %s) AS v(player_id, chance)
                   WHERE ps.player_id = v.player_id AND ps.season = {}
                     AND ps.gameweek = {} AND ps.prediction_method = {}"""
            ).format(pgsql.Literal(season), pgsql.Literal(gameweek), pgsql.Literal(method))
            psycopg2.extras.execute_values(cursor, query, values)
            count = cursor.rowcount
            conn.commit()
            return count
        finally:
            conn.close()

    def score_models(self, gameweek: int, season: str, deadline, live: Dict[int, dict]) -> Dict:
        """Score the champion and every challenger for a final GW into
        model_scores (docs/model_decisions.md D3). Returns {'scored': {method: n},
        'late': [methods skipped because a row was saved at/after the deadline]}."""
        from services.xp_models import SCORED_METHODS, score_rows
        rows = self.execute_query(
            "SELECT player_id, prediction_method, predicted_points, chance_of_playing, created_at "
            "FROM prediction_snapshots "
            "WHERE season = %s AND gameweek = %s AND prediction_method = ANY(%s)",
            (season, gameweek, list(SCORED_METHODS)),
        )
        scored, late = score_rows(rows, live, deadline)
        counts: Dict[str, int] = {}
        for _, method, *_ in scored:
            counts[method] = counts.get(method, 0) + 1
        if scored:
            conn = self.get_connection()
            try:
                cursor = conn.cursor()
                psycopg2.extras.execute_values(
                    cursor,
                    """INSERT INTO model_scores
                       (season, gameweek, player_id, prediction_method, benchmark,
                        actual_points, minutes)
                       VALUES %s
                       ON CONFLICT (season, gameweek, player_id, prediction_method)
                       DO UPDATE SET benchmark = EXCLUDED.benchmark,
                         actual_points = EXCLUDED.actual_points,
                         minutes = EXCLUDED.minutes, scored_at = NOW()
                    """,
                    [(season, gameweek) + s for s in scored]
                )
                conn.commit()
            finally:
                conn.close()
        return {'scored': counts, 'late': late}

    # ------------------------------------------------------------------
    # SCORING: compare predictions to actual results
    # ------------------------------------------------------------------
    def score_predictions(self, gameweek: int, season: str) -> int:
        """
        Join prediction_snapshots with player_gameweek_stats actuals,
        calculate errors, insert into prediction_accuracy.
        Returns number of rows scored.
        """
        query = """
            INSERT INTO prediction_accuracy
                (season, gameweek, player_id, predicted_points, actual_points,
                 absolute_error, signed_error, position, fixture_fdr, price_tier)
            SELECT DISTINCT ON (ps.player_id)
                ps.season,
                ps.gameweek,
                ps.player_id,
                ps.predicted_points,
                pgs.total_points,
                ABS(ps.predicted_points - pgs.total_points),
                ps.predicted_points - pgs.total_points,
                ps.position,
                ps.next_fixture_fdr,
                CASE
                    WHEN ps.price < 6.0 THEN 'budget'
                    WHEN ps.price <= 9.0 THEN 'mid'
                    ELSE 'premium'
                END
            FROM prediction_snapshots ps
            JOIN players p
                ON LOWER(TRIM(p.web_name)) = LOWER(TRIM(ps.player_name))
            JOIN (
                SELECT season, gameweek, player_name, SUM(total_points) AS total_points
                FROM player_gameweek_stats
                GROUP BY season, gameweek, player_name
            ) pgs
                ON LOWER(TRIM(pgs.player_name)) = LOWER(TRIM(p.first_name || ' ' || p.second_name))
                AND pgs.gameweek = ps.gameweek
                AND pgs.season = ps.season
            WHERE ps.season = %s
              AND ps.gameweek = %s
              AND ps.prediction_method = 'ppg_x_fdr'
            ORDER BY ps.player_id
            ON CONFLICT (season, gameweek, player_id) DO UPDATE SET
                predicted_points = EXCLUDED.predicted_points,
                actual_points = EXCLUDED.actual_points,
                absolute_error = EXCLUDED.absolute_error,
                signed_error = EXCLUDED.signed_error,
                scored_at = NOW()
        """
        conn = self.get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(query, (season, gameweek))
            count = cursor.rowcount
            conn.commit()
            logger.info(f"Scored {count} predictions for GW{gameweek}")
            return count
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # DASHBOARD QUERIES
    # ------------------------------------------------------------------
    def get_accuracy_summary(self, season: str, gameweeks: int = 5) -> Dict:
        """Overall MAE, RMSE, bias, sample size over last N scored GWs."""
        rows = self.execute_query("""
            SELECT
                COUNT(*) AS sample_size,
                ROUND(AVG(absolute_error)::numeric, 2) AS mae,
                ROUND(SQRT(AVG(signed_error * signed_error))::numeric, 2) AS rmse,
                ROUND(AVG(signed_error)::numeric, 2) AS bias
            FROM prediction_accuracy
            WHERE season = %s
              AND gameweek >= (
                  SELECT COALESCE(MAX(gameweek), 0) - %s + 1
                  FROM prediction_accuracy WHERE season = %s
              )
        """, (season, gameweeks, season))
        return rows[0] if rows else {'sample_size': 0, 'mae': 0, 'rmse': 0, 'bias': 0}

    def get_captain_call_scorecard(self, season: str) -> Dict:
        """Fanap's captain call + verdict for every scored GW this season.

        Pulls the #1 of each GW's captain model (gw_recap.captain_results[0],
        ranked by captain_score) — the same "Fanap's pick" used on /gw-recap.
        Returns {'calls': [...], 'hit_rate', 'good', 'total'} where hit_rate is
        the % of GWs whose pick had a good outcome.
        """
        import json as _json
        rows = self.execute_query(
            "SELECT gameweek, captain_results FROM gw_recap WHERE season = %s ORDER BY gameweek",
            (season,),
        )
        calls = []
        good = 0
        for r in rows or []:
            cr = r.get('captain_results')
            if isinstance(cr, str):
                try:
                    cr = _json.loads(cr)
                except Exception:
                    logger.warning("corrupt captain_results JSON in accuracy row", exc_info=True)
                    cr = []
            if not cr:
                continue
            top = cr[0]
            verdict = top.get('verdict', '') or ''
            is_good = 'good outcome' in verdict.lower()
            if is_good:
                good += 1
            calls.append({
                'gameweek': r.get('gameweek'),
                'name': top.get('name', '—'),
                'actual_points': top.get('actual_points', 0),
                'verdict': verdict,
                'captain_score': top.get('captain_score'),
                'good_outcome': is_good,
            })
        total = len(calls)
        return {
            'calls': calls,
            'good': good,
            'total': total,
            'hit_rate': round(100 * good / total) if total else None,
            # First graded GW, so the page can say "tracked from GW{n}" instead
            # of implying earlier GWs were graded (no backfill of past calls).
            'tracked_from': calls[0]['gameweek'] if calls else None,
        }

    def get_accuracy_by_gameweek(self, season: str, min_sample: int = 30,
                                 deadlines: Optional[Dict] = None) -> Dict:
        """
        Per-GW predicted vs actual rollup for the user-facing accuracy page.

        Reads prediction_accuracy only (one row per scored player per GW).
        Returns a dict with:
          - 'rows': every scored GW (low-n included, flagged via 'is_low_n';
                    with `deadlines` {gw: aware datetime}, predictions captured
                    at/after the deadline are flagged via 'captured_late')
          - 'summary': headline MAE/RMSE/bias/sample over GWs with >= min_sample
                       predictions only (so tiny edge GWs like a 2-player GW26
                       can't skew the headline numbers)

        MAE is AVG(absolute_error), matching score_predictions() and
        get_accuracy_summary() exactly, so the headline reconciles with a raw
        AVG(absolute_error) query on the same table.
        """
        rows = self.execute_query("""
            SELECT
                gameweek,
                COUNT(*)                                              AS sample_size,
                ROUND(SUM(predicted_points)::numeric, 1)             AS total_predicted,
                SUM(actual_points)                                   AS total_actual,
                ROUND(AVG(predicted_points)::numeric, 2)            AS avg_predicted,
                ROUND(AVG(actual_points)::numeric, 2)               AS avg_actual,
                ROUND(AVG(absolute_error)::numeric, 2)             AS mae,
                ROUND(AVG(signed_error)::numeric, 2)               AS bias,
                ROUND(SQRT(AVG(signed_error * signed_error))::numeric, 2) AS rmse
            FROM prediction_accuracy
            WHERE season = %s
            GROUP BY gameweek
            ORDER BY gameweek
        """, (season,))

        for r in rows:
            r['is_low_n'] = int(r['sample_size']) < min_sample
            r['captured_late'] = False

        # A prediction snapshot captured at/after the deadline isn't a
        # pre-deadline prediction (2026-27 GW2 was taken after kickoff). Flag
        # it rather than present it like the rest.
        if deadlines and rows:
            captured = {
                c['gameweek']: c['captured_at'].replace(tzinfo=timezone.utc)
                for c in self.execute_query("""
                    SELECT gameweek, MIN(created_at) AS captured_at
                    FROM prediction_snapshots
                    WHERE season = %s AND prediction_method = 'ppg_x_fdr'
                    GROUP BY gameweek
                """, (season,))
                if c.get('captured_at')
            }
            for r in rows:
                at, dl = captured.get(r['gameweek']), deadlines.get(r['gameweek'])
                r['captured_at'] = at
                r['captured_late'] = bool(at and dl and at >= dl)

        # Headline summary excludes low-n GWs. Computed in one pass over the
        # same table so it is provably the AVG(absolute_error) of the kept GWs.
        summary = self.execute_query("""
            SELECT
                COUNT(*)                                              AS sample_size,
                ROUND(AVG(absolute_error)::numeric, 2)             AS mae,
                ROUND(SQRT(AVG(signed_error * signed_error))::numeric, 2) AS rmse,
                ROUND(AVG(signed_error)::numeric, 2)               AS bias,
                MIN(gameweek)                                        AS first_gw,
                MAX(gameweek)                                        AS last_gw,
                COUNT(DISTINCT gameweek)                             AS gw_count
            FROM prediction_accuracy
            WHERE season = %s
              AND gameweek IN (
                  SELECT gameweek FROM prediction_accuracy
                  WHERE season = %s
                  GROUP BY gameweek
                  HAVING COUNT(*) >= %s
              )
        """, (season, season, min_sample))

        return {
            'rows': rows,
            'summary': summary[0] if summary else {},
            'min_sample': min_sample,
        }

    def get_model_comparison(self, season: str) -> Dict:
        """
        Head-to-head accuracy of the two independent point-prediction models,
        scored against identical actuals on the same matched player-rows:

          - Captain model  -> captain_score_log.adjusted_mean / empirical_mean
          - PPG×FDR model   -> prediction_snapshots.predicted_points

        Joined on (season, gameweek, player_id) across all three tables, so
        every model is measured on exactly the same population. The pool is the
        ~50 captain-worthy players logged per GW (where captain_score_log has
        rows), NOT the full projection pool — so MAE here runs higher than the
        full-pool figure on get_accuracy_by_gameweek().

        Both feeder tables self-extend each GW, so this needs no new logging.
        Returns {'overall': {...}, 'by_gameweek': [...]}.
        """
        # Common base: one row per matched (gw, player) with all three preds
        # and the shared actual. Built once as a CTE, aggregated two ways.
        base = """
            WITH matched AS (
                SELECT csl.gameweek,
                       csl.adjusted_mean::numeric   AS cap_adj,
                       csl.empirical_mean::numeric  AS cap_emp,
                       ps.predicted_points::numeric AS ppg_pred,
                       pa.actual_points::numeric    AS actual
                FROM captain_score_log csl
                JOIN prediction_snapshots ps
                  ON ps.gameweek = csl.gameweek AND ps.player_id = csl.player_id
                 AND ps.season = csl.season AND ps.prediction_method = 'ppg_x_fdr'
                JOIN prediction_accuracy pa
                  ON pa.gameweek = csl.gameweek AND pa.player_id = csl.player_id
                 AND pa.season = csl.season
                WHERE csl.season = %s
                  AND csl.adjusted_mean IS NOT NULL
            )
        """

        overall = self.execute_query(base + """
            SELECT
                COUNT(*) AS sample_size,
                COUNT(DISTINCT gameweek) AS gw_count,
                ROUND(AVG(ABS(cap_adj  - actual))::numeric, 3) AS cap_adj_mae,
                ROUND(AVG(cap_adj  - actual)::numeric, 2)      AS cap_adj_bias,
                ROUND(AVG(ABS(cap_emp  - actual))::numeric, 3) AS cap_emp_mae,
                ROUND(AVG(ABS(ppg_pred - actual))::numeric, 3) AS ppg_mae,
                ROUND(AVG(ppg_pred - actual)::numeric, 2)      AS ppg_bias
            FROM matched
        """, (season,))

        by_gameweek = self.execute_query(base + """
            SELECT
                gameweek,
                COUNT(*) AS sample_size,
                ROUND(AVG(ABS(cap_adj  - actual))::numeric, 2) AS cap_adj_mae,
                ROUND(AVG(ABS(ppg_pred - actual))::numeric, 2) AS ppg_mae
            FROM matched
            GROUP BY gameweek
            ORDER BY gameweek
        """, (season,))

        result = overall[0] if overall else {}
        if result and result.get('sample_size'):
            cap = result.get('cap_adj_mae')
            ppg = result.get('ppg_mae')
            if cap is not None and ppg is not None:
                result['winner'] = 'captain' if float(cap) < float(ppg) else \
                                   'ppg' if float(ppg) < float(cap) else 'tie'
        # Flag each GW's winner for the per-GW table
        for r in by_gameweek:
            c, p = r.get('cap_adj_mae'), r.get('ppg_mae')
            r['winner'] = ('captain' if c is not None and p is not None and float(c) < float(p)
                           else 'ppg' if c is not None and p is not None and float(p) < float(c)
                           else 'tie')
        return {'overall': result, 'by_gameweek': by_gameweek}

    def get_accuracy_by_position(self, season: str, gameweeks: int = 5) -> List[Dict]:
        """MAE/bias per position over last N scored GWs."""
        return self.execute_query("""
            SELECT
                position,
                COUNT(*) AS sample_size,
                ROUND(AVG(absolute_error)::numeric, 2) AS mae,
                ROUND(AVG(signed_error)::numeric, 2) AS bias
            FROM prediction_accuracy
            WHERE season = %s
              AND gameweek >= (
                  SELECT COALESCE(MAX(gameweek), 0) - %s + 1
                  FROM prediction_accuracy WHERE season = %s
              )
            GROUP BY position
            ORDER BY position
        """, (season, gameweeks, season))

    def get_accuracy_by_fdr(self, season: str, gameweeks: int = 5) -> List[Dict]:
        """MAE/bias per FDR bracket with current multiplier."""
        return self.execute_query("""
            SELECT
                CASE
                    WHEN fixture_fdr <= 2 THEN 'Easy (1-2)'
                    WHEN fixture_fdr = 3  THEN 'Medium (3)'
                    ELSE 'Hard (4-5)'
                END AS fdr_bracket,
                CASE
                    WHEN fixture_fdr <= 2 THEN 1.30
                    WHEN fixture_fdr = 3  THEN 1.00
                    ELSE 0.75
                END AS current_multiplier,
                COUNT(*) AS sample_size,
                ROUND(AVG(absolute_error)::numeric, 2) AS mae,
                ROUND(AVG(signed_error)::numeric, 2) AS bias
            FROM prediction_accuracy
            WHERE season = %s
              AND gameweek >= (
                  SELECT COALESCE(MAX(gameweek), 0) - %s + 1
                  FROM prediction_accuracy WHERE season = %s
              )
            GROUP BY fdr_bracket, current_multiplier
            ORDER BY current_multiplier DESC
        """, (season, gameweeks, season))

    def get_accuracy_by_price_tier(self, season: str, gameweeks: int = 5) -> List[Dict]:
        """MAE/bias per price tier."""
        return self.execute_query("""
            SELECT
                price_tier,
                COUNT(*) AS sample_size,
                ROUND(AVG(absolute_error)::numeric, 2) AS mae,
                ROUND(AVG(signed_error)::numeric, 2) AS bias
            FROM prediction_accuracy
            WHERE season = %s
              AND gameweek >= (
                  SELECT COALESCE(MAX(gameweek), 0) - %s + 1
                  FROM prediction_accuracy WHERE season = %s
              )
            GROUP BY price_tier
            ORDER BY
                CASE price_tier
                    WHEN 'budget' THEN 1
                    WHEN 'mid' THEN 2
                    WHEN 'premium' THEN 3
                END
        """, (season, gameweeks, season))

    def get_top_mispredictions(self, season: str, gameweek: int, limit: int = 15) -> List[Dict]:
        """Biggest misses for a specific GW."""
        return self.execute_query("""
            SELECT
                pa.player_id,
                ps.player_name,
                pa.position,
                pa.predicted_points,
                pa.actual_points,
                pa.signed_error,
                pa.absolute_error,
                pa.fixture_fdr,
                pa.price_tier
            FROM prediction_accuracy pa
            JOIN prediction_snapshots ps
                ON ps.player_id = pa.player_id
                AND ps.gameweek = pa.gameweek
                AND ps.season = pa.season
                AND ps.prediction_method = 'ppg_x_fdr'
            WHERE pa.season = %s AND pa.gameweek = %s
            ORDER BY pa.absolute_error DESC
            LIMIT %s
        """, (season, gameweek, limit))

    def get_latest_scored_gameweek(self, season: str) -> Optional[int]:
        """Get the most recent gameweek that has been scored."""
        rows = self.execute_query(
            "SELECT MAX(gameweek) AS gw FROM prediction_accuracy WHERE season = %s",
            (season,)
        )
        return rows[0]['gw'] if rows and rows[0]['gw'] else None

    # ------------------------------------------------------------------
    # FDR MULTIPLIER RECALIBRATION
    # ------------------------------------------------------------------
    def recalibrate_multipliers(self, season: str) -> Dict:
        """
        Adjust FDR multipliers based on observed bias over the last 5 GWs.
        Conservative: 0.02 learning rate, ±0.05 max adjustment, 50 sample min.
        Returns dict of changes made.
        """
        fdr_data = self.get_accuracy_by_fdr(season, gameweeks=5)
        if not fdr_data:
            logger.info("No FDR accuracy data — skipping recalibration")
            return {}

        # Map the SQL bracket labels to our bracket keys
        bracket_map = {
            'Easy (1-2)': 'easy',
            'Medium (3)': 'medium',
            'Hard (4-5)': 'hard',
        }

        changes = {}
        conn = self.get_connection()
        try:
            cursor = conn.cursor()
            for row in fdr_data:
                bracket = bracket_map.get(row['fdr_bracket'])
                if not bracket:
                    continue

                sample_size = int(row['sample_size'])
                if sample_size < 50:
                    logger.info(f"FDR {bracket}: only {sample_size} samples (need 50) — skipping")
                    continue

                bias = float(row['bias'])
                defaults = FDR_DEFAULTS[bracket]

                # Get current multiplier from DB or use default
                cursor.execute(
                    "SELECT multiplier FROM fdr_multipliers WHERE season = %s AND fdr_bracket = %s",
                    (season, bracket)
                )
                db_row = cursor.fetchone()
                current = float(db_row[0]) if db_row else defaults['default']

                # Adjustment: negative bias means underpredicting → increase multiplier
                raw_adjustment = -bias * 0.02
                adjustment = max(-0.05, min(0.05, raw_adjustment))
                new_multiplier = max(defaults['min'], min(defaults['max'], round(current + adjustment, 2)))

                if new_multiplier == current:
                    logger.info(f"FDR {bracket}: no change needed (bias={bias}, mult={current})")
                    continue

                cursor.execute("""
                    INSERT INTO fdr_multipliers (season, fdr_bracket, multiplier, previous_multiplier, bias_at_adjustment, sample_size, adjusted_at)
                    VALUES (%s, %s, %s, %s, %s, %s, NOW())
                    ON CONFLICT (season, fdr_bracket) DO UPDATE SET
                        multiplier = EXCLUDED.multiplier,
                        previous_multiplier = EXCLUDED.previous_multiplier,
                        bias_at_adjustment = EXCLUDED.bias_at_adjustment,
                        sample_size = EXCLUDED.sample_size,
                        adjusted_at = NOW()
                """, (season, bracket, new_multiplier, current, bias, sample_size))

                changes[bracket] = {
                    'previous': current,
                    'new': new_multiplier,
                    'adjustment': round(adjustment, 4),
                    'bias': bias,
                    'sample_size': sample_size,
                }
                logger.info(f"FDR {bracket}: {current} → {new_multiplier} (bias={bias}, adj={adjustment:.4f}, n={sample_size})")

            # --- Price tier recalibration ---
            price_tier_data = self.get_accuracy_by_price_tier(season, gameweeks=5)
            tier_map = {'budget': 'budget', 'mid': 'mid', 'premium': 'premium'}

            for row in price_tier_data:
                # get_accuracy_by_price_tier returns price_tier as the raw value
                tier = tier_map.get(row.get('price_tier'))
                if not tier:
                    continue

                sample_size = int(row['sample_size'])
                if sample_size < 20:  # lower threshold than FDR — fewer premium players
                    logger.info(f"Price tier {tier}: only {sample_size} samples (need 20) — skipping")
                    continue

                bias = float(row['bias'])
                defaults = PRICE_TIER_DEFAULTS[tier]

                cursor.execute(
                    "SELECT multiplier FROM price_tier_multipliers WHERE season = %s AND price_tier = %s",
                    (season, tier)
                )
                db_row = cursor.fetchone()
                current = float(db_row[0]) if db_row else defaults['default']

                raw_adjustment = -bias * 0.02
                adjustment = max(-0.05, min(0.05, raw_adjustment))
                new_multiplier = max(defaults['min'], min(defaults['max'], round(current + adjustment, 3)))

                if new_multiplier == current:
                    logger.info(f"Price tier {tier}: no change needed (bias={bias}, mult={current})")
                    continue

                cursor.execute("""
                    INSERT INTO price_tier_multipliers
                        (season, price_tier, multiplier, previous_multiplier, bias_at_adjustment, sample_size, adjusted_at)
                    VALUES (%s, %s, %s, %s, %s, %s, NOW())
                    ON CONFLICT (season, price_tier) DO UPDATE SET
                        multiplier = EXCLUDED.multiplier,
                        previous_multiplier = EXCLUDED.previous_multiplier,
                        bias_at_adjustment = EXCLUDED.bias_at_adjustment,
                        sample_size = EXCLUDED.sample_size,
                        adjusted_at = NOW()
                """, (season, tier, new_multiplier, current, bias, sample_size))

                changes[f'price_{tier}'] = {
                    'previous': current,
                    'new': new_multiplier,
                    'adjustment': round(adjustment, 4),
                    'bias': bias,
                    'sample_size': sample_size,
                }
                logger.info(f"Price tier {tier}: {current} → {new_multiplier} (bias={bias}, adj={adjustment:.4f}, n={sample_size})")

            conn.commit()
        finally:
            conn.close()

        # Invalidate caches so new values are picked up immediately
        global _multiplier_cache_time, _price_tier_cache_time
        _multiplier_cache_time = 0
        _price_tier_cache_time = 0

        return changes

    def get_current_multipliers(self, season: str) -> List[Dict]:
        """Get current multiplier state for the admin dashboard."""
        rows = self.execute_query("""
            SELECT fdr_bracket, multiplier, previous_multiplier,
                   bias_at_adjustment, sample_size, adjusted_at
            FROM fdr_multipliers
            WHERE season = %s
            ORDER BY
                CASE fdr_bracket
                    WHEN 'easy' THEN 1
                    WHEN 'medium' THEN 2
                    WHEN 'hard' THEN 3
                END
        """, (season,))

        # Enrich with defaults
        result = []
        for bracket in ['easy', 'medium', 'hard']:
            defaults = FDR_DEFAULTS[bracket]
            db_row = next((r for r in rows if r['fdr_bracket'] == bracket), None)
            result.append({
                'bracket': bracket,
                'default': defaults['default'],
                'current': float(db_row['multiplier']) if db_row else defaults['default'],
                'previous': float(db_row['previous_multiplier']) if db_row and db_row['previous_multiplier'] else None,
                'bias': float(db_row['bias_at_adjustment']) if db_row and db_row['bias_at_adjustment'] else None,
                'sample_size': db_row['sample_size'] if db_row else None,
                'adjusted_at': db_row['adjusted_at'] if db_row else None,
                'is_adjusted': db_row is not None and float(db_row['multiplier']) != defaults['default'],
            })
        return result


# Singleton
_instance = None

def get_prediction_feedback_service() -> PredictionFeedbackService:
    global _instance
    if _instance is None:
        _instance = PredictionFeedbackService()
    return _instance
