"""
Decision Quality Service
Scores FPL transfers on process quality (0-100), separate from outcome.
"""
import os
import psycopg2
import logging
import time
from typing import Dict, List, Optional

from dotenv import load_dotenv

from services.season import get_current_season

load_dotenv()
logger = logging.getLogger(__name__)

# Module-level cache
_dq_cache: Dict = {}
_dq_cache_time: Dict = {}
DQ_CACHE_TTL = 300  # 5 minutes

CURRENT_SEASON = get_current_season()

FDR_SCORE_MAP = {1: 95, 2: 85, 3: 60, 4: 35, 5: 10}


class DecisionQualityService:
    """Scores FPL transfers on process quality (0-100)"""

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

    # =========================================================================
    # SCORING
    # =========================================================================

    def grade_transfer(
        self,
        player_in_id: int,
        player_out_id: int,
        gameweek: int,
        season: str,
        hours_before_deadline: Optional[float]
    ) -> Dict:
        """Grade a transfer 0-100 on process quality."""

        # Fetch snapshots for both players
        snap_query = """
            SELECT player_id, form_value, next_fixture_fdr
            FROM prediction_snapshots
            WHERE season = %s AND gameweek = %s AND player_id = ANY(%s)
              AND prediction_method = 'ppg_x_fdr'
        """
        snaps = self.execute_query(snap_query, (season, gameweek, [player_in_id, player_out_id]))
        snap_map = {s['player_id']: s for s in snaps}

        snap_in = snap_map.get(player_in_id)
        snap_out = snap_map.get(player_out_id)

        # Fixture score (25%) — based on player_in FDR
        if snap_in and snap_in.get('next_fixture_fdr'):
            fixture_score = FDR_SCORE_MAP.get(int(snap_in['next_fixture_fdr']), 60)
        else:
            fixture_score = 60

        # Form score (30%) — delta of form_value in vs out, normalized [-8,+8] -> [0,100]
        if snap_in and snap_out and snap_in.get('form_value') is not None and snap_out.get('form_value') is not None:
            delta = float(snap_in['form_value']) - float(snap_out['form_value'])
            form_score = int(min(100, max(0, (delta + 8) / 16 * 100)))
        else:
            form_score = 50

        # Timing score (15%)
        if hours_before_deadline is None:
            timing_score = 50
        elif hours_before_deadline >= 96:
            timing_score = 100
        elif hours_before_deadline >= 72:
            timing_score = 80
        elif hours_before_deadline >= 48:
            timing_score = 65
        elif hours_before_deadline >= 24:
            timing_score = 50
        else:
            timing_score = 30

        # Fit score (20%) — both form AND fixture better = 100, one = 60, neither = 20
        form_better = (snap_in and snap_out and
                       snap_in.get('form_value') is not None and
                       snap_out.get('form_value') is not None and
                       float(snap_in['form_value']) > float(snap_out['form_value']))
        fixture_better = (snap_in and snap_in.get('next_fixture_fdr') is not None and
                          (not snap_out or snap_out.get('next_fixture_fdr') is None or
                           int(snap_in['next_fixture_fdr']) < int(snap_out.get('next_fixture_fdr', 3))))
        if form_better and fixture_better:
            fit_score = 100
        elif form_better or fixture_better:
            fit_score = 60
        else:
            fit_score = 20

        # Positioning score (10%) — is player_in rising in ownership?
        own_query = """
            SELECT is_rising, is_falling
            FROM ownership_snapshots
            WHERE player_id = %s AND season = %s
            ORDER BY gameweek DESC, snapshot_at DESC
            LIMIT 1
        """
        own_rows = self.execute_query(own_query, (player_in_id, season))
        if own_rows:
            if own_rows[0].get('is_rising'):
                positioning_score = 100
            elif own_rows[0].get('is_falling'):
                positioning_score = 20
            else:
                positioning_score = 50
        else:
            positioning_score = 50

        # Weighted overall
        overall = int(
            fixture_score * 0.25 +
            form_score * 0.30 +
            timing_score * 0.15 +
            fit_score * 0.20 +
            positioning_score * 0.10
        )

        # Label
        if overall >= 80:
            label = 'Good Process'
        elif overall >= 60:
            label = 'Calculated Bet'
        elif overall >= 40:
            label = 'Reactive Move'
        else:
            label = 'Panic Move'

        return {
            'overall': overall,
            'fixture_score': fixture_score,
            'form_score': form_score,
            'timing_score': timing_score,
            'fit_score': fit_score,
            'positioning_score': positioning_score,
            'decision_label': label,
        }

    def record_decision(
        self,
        user_id: int,
        season: str,
        gameweek: int,
        player_in_id: int,
        player_in_name: str,
        player_out_id: int,
        player_out_name: str,
        hours_before_deadline: Optional[float]
    ) -> Optional[int]:
        """Grade and upsert a transfer decision. Returns row id or None."""
        try:
            grade = self.grade_transfer(
                player_in_id, player_out_id, gameweek, season, hours_before_deadline
            )
            query = """
                INSERT INTO transfer_decision_quality (
                    user_id, season, gameweek,
                    player_in_id, player_in_name,
                    player_out_id, player_out_name,
                    decision_score, fixture_score, form_score,
                    timing_score, fit_score, positioning_score, decision_label
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (user_id, season, gameweek, player_in_id, player_out_id)
                DO UPDATE SET
                    decision_score = EXCLUDED.decision_score,
                    fixture_score = EXCLUDED.fixture_score,
                    form_score = EXCLUDED.form_score,
                    timing_score = EXCLUDED.timing_score,
                    fit_score = EXCLUDED.fit_score,
                    positioning_score = EXCLUDED.positioning_score,
                    decision_label = EXCLUDED.decision_label
                RETURNING id
            """
            return self.execute_write(query, (
                user_id, season, gameweek,
                player_in_id, player_in_name,
                player_out_id, player_out_name,
                grade['overall'], grade['fixture_score'], grade['form_score'],
                grade['timing_score'], grade['fit_score'], grade['positioning_score'],
                grade['decision_label']
            ))
        except Exception as e:
            logger.warning(f"record_decision error: {e}")
            return None

    def score_outcomes(self, user_id: int, gameweek: int, season: str) -> int:
        """
        After GW completes, compute approximate points for each recorded decision.
        Uses goals_scored*6 + assists*3 + clean_sheets*4 since total_points not in table.
        Returns number of decisions updated.
        """
        try:
            decisions = self.execute_query("""
                SELECT id, player_in_id, player_out_id, player_in_name, player_out_name
                FROM transfer_decision_quality
                WHERE user_id = %s AND season = %s AND gameweek = %s
                  AND player_in_points_scored IS NULL
            """, (user_id, season, gameweek))

            updated = 0
            for d in decisions:
                # player_gameweek_stats has no player_id column — match by player_name
                def get_pts(name):
                    rows = self.execute_query("""
                        SELECT COALESCE(goals_scored, 0) * 6 +
                               COALESCE(assists, 0) * 3 +
                               COALESCE(clean_sheets, 0) * 4 AS approx_pts
                        FROM player_gameweek_stats
                        WHERE season = %s AND gameweek = %s
                          AND LOWER(TRIM(player_name)) = LOWER(TRIM(%s))
                        LIMIT 1
                    """, (season, gameweek, name))
                    return rows[0]['approx_pts'] if rows else None

                in_pts = get_pts(d['player_in_name'])
                out_pts = get_pts(d['player_out_name'])

                if in_pts is None and out_pts is None:
                    continue

                in_pts = in_pts or 0
                out_pts = out_pts or 0

                if in_pts > out_pts:
                    outcome = 'Good Outcome'
                elif in_pts == out_pts:
                    outcome = 'Neutral'
                else:
                    outcome = 'Bad Outcome'

                self.execute_write("""
                    UPDATE transfer_decision_quality
                    SET player_in_points_scored = %s,
                        player_out_points_scored = %s,
                        outcome_label = %s
                    WHERE id = %s
                """, (in_pts, out_pts, outcome, d['id']))
                updated += 1

            return updated
        except Exception as e:
            logger.warning(f"score_outcomes error: {e}")
            return 0

    # =========================================================================
    # QUERY METHODS
    # =========================================================================

    def get_decisions_for_user(self, user_id: int, season: str, limit: int = 20) -> List[Dict]:
        cache_key = f"decisions_{user_id}_{season}"
        now = time.time()
        if cache_key in _dq_cache and now - _dq_cache_time.get(cache_key, 0) < DQ_CACHE_TTL:
            return _dq_cache[cache_key]

        rows = self.execute_query("""
            SELECT * FROM transfer_decision_quality
            WHERE user_id = %s AND season = %s
            ORDER BY gameweek DESC, created_at DESC
            LIMIT %s
        """, (user_id, season, limit))

        _dq_cache[cache_key] = rows
        _dq_cache_time[cache_key] = now
        return rows

    def compute_decision_quality_average(self, user_id: int, season: str) -> Dict:
        cache_key = f"dqa_{user_id}_{season}"
        now = time.time()
        if cache_key in _dq_cache and now - _dq_cache_time.get(cache_key, 0) < DQ_CACHE_TTL:
            return _dq_cache[cache_key]

        rows = self.execute_query("""
            SELECT AVG(decision_score)::NUMERIC(5,1) AS avg_score,
                   COUNT(*) AS total_decisions,
                   SUM(CASE WHEN outcome_label = 'Good Outcome' THEN 1 ELSE 0 END) AS good_outcomes,
                   SUM(CASE WHEN outcome_label IS NOT NULL THEN 1 ELSE 0 END) AS scored_decisions
            FROM transfer_decision_quality
            WHERE user_id = %s AND season = %s
        """, (user_id, season))

        if rows and rows[0]['total_decisions']:
            r = rows[0]
            scored = r['scored_decisions'] or 0
            good = r['good_outcomes'] or 0
            result = {
                'avg_score': float(r['avg_score'] or 0),
                'total_decisions': int(r['total_decisions']),
                'outcome_rate': round(good / scored * 100, 1) if scored > 0 else None,
            }
        else:
            result = {'avg_score': 0, 'total_decisions': 0, 'outcome_rate': None}

        _dq_cache[cache_key] = result
        _dq_cache_time[cache_key] = now
        return result

    def get_decision_matrix(self, user_id: int, season: str) -> Dict:
        """
        2x2 matrix: process (good/bad) x outcome (good/bad).
        Good Process = decision_score >= 60.
        """
        cache_key = f"matrix_{user_id}_{season}"
        now = time.time()
        if cache_key in _dq_cache and now - _dq_cache_time.get(cache_key, 0) < DQ_CACHE_TTL:
            return _dq_cache[cache_key]

        rows = self.execute_query("""
            SELECT decision_score, outcome_label,
                   player_in_name, player_out_name, gameweek
            FROM transfer_decision_quality
            WHERE user_id = %s AND season = %s
            ORDER BY gameweek DESC
        """, (user_id, season))

        good_good = []  # Good process + Good outcome
        good_bad = []   # Good process + Bad outcome (Unlucky)
        bad_good = []   # Bad process + Good outcome (Lucky)
        bad_bad = []    # Bad process + Bad outcome
        pending = []    # No outcome yet

        for r in rows:
            score = r.get('decision_score', 0) or 0
            outcome = r.get('outcome_label')
            label = f"GW{r['gameweek']}: {r['player_in_name']} ← {r['player_out_name']}"
            entry = {'label': label, 'score': score, 'gameweek': r['gameweek']}

            good_process = score >= 60

            if outcome is None:
                pending.append(entry)
            elif outcome == 'Good Outcome':
                if good_process:
                    good_good.append(entry)
                else:
                    bad_good.append(entry)
            else:
                if good_process:
                    good_bad.append(entry)
                else:
                    bad_bad.append(entry)

        result = {
            'good_good': good_good[:3],
            'good_bad': good_bad[:3],
            'bad_good': bad_good[:3],
            'bad_bad': bad_bad[:3],
            'pending': pending[:5],
        }

        _dq_cache[cache_key] = result
        _dq_cache_time[cache_key] = now
        return result


_instance: Optional[DecisionQualityService] = None


def get_decision_quality_service() -> DecisionQualityService:
    global _instance
    if _instance is None:
        _instance = DecisionQualityService()
    return _instance
