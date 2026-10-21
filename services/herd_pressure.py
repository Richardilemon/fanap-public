"""
Herd Pressure Service
Tracks crowd behavior, ownership trends, and contrarian opportunities
"""
import os
import psycopg2
from psycopg2 import pool
from datetime import datetime, timedelta
from typing import Dict, List, Optional
import logging
import json
import statistics
from decimal import Decimal

from dotenv import load_dotenv


class DecimalEncoder(json.JSONEncoder):
    """JSON encoder that handles Decimal types"""
    def default(self, obj):
        if isinstance(obj, Decimal):
            return float(obj)
        return super().default(obj)

load_dotenv()

logger = logging.getLogger(__name__)

# Import the FPL API client
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))
from fpl_api_client import FPLAPIClient

from services.season import get_current_season


class HerdPressureService:
    """Tracks crowd behavior and ownership trends"""

    CURRENT_SEASON = get_current_season()

    # Wave 2c — transfer-out anomaly detection (Priority 6).
    # Compare a player's current transfers_out to their OWN rolling baseline
    # so a player who normally sees 5k getting 50k (10× anomaly) is flagged
    # while a player who normally sees 80k getting 90k (noise) is not.
    ANOMALY_LOOKBACK = 4        # prior GWs forming the baseline
    ANOMALY_MIN_BASELINE = 2    # need >= this many prior GWs, else fall back
    ANOMALY_THRESHOLD = 1.5     # z-score cutoff (~93rd percentile)

    def __init__(self):
        self.database_url = os.getenv("DATABASE_URL")
        if not self.database_url:
            raise ValueError("DATABASE_URL not found in environment")
        self.fpl_client = FPLAPIClient()

    def get_connection(self):
        """Get a database connection"""
        return psycopg2.connect(self.database_url, sslmode='require')

    def execute_query(self, query: str, params: tuple = None) -> List[Dict]:
        """Execute a SELECT query and return results as list of dicts"""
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

    def execute_write(self, query: str, params: tuple = None) -> None:
        """Execute an INSERT/UPDATE query"""
        conn = self.get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(query, params or ())
            conn.commit()
        finally:
            conn.close()

    def execute_many(self, query: str, params_list: List[tuple]) -> None:
        """Execute multiple INSERT/UPDATE queries"""
        conn = self.get_connection()
        try:
            cursor = conn.cursor()
            cursor.executemany(query, params_list)
            conn.commit()
        finally:
            conn.close()

    # =========================================================================
    # DATA CAPTURE METHODS
    # =========================================================================

    def capture_ownership_snapshot(self, gameweek: int) -> int:
        """
        Capture current ownership data for all players from FPL API.
        Returns number of players captured.
        """
        logger.info(f"Capturing ownership snapshot for GW{gameweek}...")

        # Fetch bootstrap data
        bootstrap = self.fpl_client.get_bootstrap_static()
        if not bootstrap:
            logger.error("Failed to fetch bootstrap data")
            return 0

        players = bootstrap.get('elements', [])
        teams = {t['id']: t for t in bootstrap.get('teams', [])}

        # Prepare data for insert
        snapshot_data = []
        for player in players:
            team = teams.get(player.get('team'))
            team_name = team.get('name', 'Unknown') if team else 'Unknown'

            # Map position
            position_map = {1: 'GKP', 2: 'DEF', 3: 'MID', 4: 'FWD'}
            position = position_map.get(player.get('element_type'), 'UNK')

            # Get ownership percentage
            ownership = float(player.get('selected_by_percent', 0))

            # Get transfer data
            transfers_in = player.get('transfers_in_event', 0)
            transfers_out = player.get('transfers_out_event', 0)
            net_transfers = transfers_in - transfers_out

            # Determine flags
            is_template = ownership >= 20  # Top owned players
            is_rising = net_transfers > 50000
            is_falling = net_transfers < -50000

            snapshot_data.append((
                self.CURRENT_SEASON,
                gameweek,
                player.get('id'),
                player.get('web_name', 'Unknown'),
                team_name,
                position,
                ownership,
                net_transfers,
                transfers_in,
                transfers_out,
                is_template,
                is_rising,
                is_falling
            ))

        # Insert into database (upsert)
        query = """
            INSERT INTO ownership_snapshots (
                season, gameweek, player_id, player_name, team_name, position,
                overall_ownership, net_transfers, transfers_in, transfers_out,
                is_template, is_rising, is_falling, snapshot_date
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, CURRENT_DATE)
            ON CONFLICT (season, gameweek, player_id, snapshot_date)
            DO UPDATE SET
                overall_ownership = EXCLUDED.overall_ownership,
                net_transfers = EXCLUDED.net_transfers,
                transfers_in = EXCLUDED.transfers_in,
                transfers_out = EXCLUDED.transfers_out,
                is_template = EXCLUDED.is_template,
                is_rising = EXCLUDED.is_rising,
                is_falling = EXCLUDED.is_falling,
                snapshot_at = NOW()
        """

        conn = self.get_connection()
        try:
            cursor = conn.cursor()
            for data in snapshot_data:
                cursor.execute(query, data)
            conn.commit()
            logger.info(f"Captured ownership for {len(snapshot_data)} players")
            return len(snapshot_data)
        except Exception as e:
            logger.error(f"Error capturing ownership snapshot: {e}")
            conn.rollback()
            return 0
        finally:
            conn.close()

    def calculate_herd_metrics(self, gameweek: int) -> Dict:
        """
        Calculate and store weekly herd pressure metrics.
        """
        logger.info(f"Calculating herd metrics for GW{gameweek}...")

        # Get template players (top 15 by ownership)
        template_query = """
            WITH latest AS (
                SELECT DISTINCT ON (player_id)
                    player_id, player_name, overall_ownership, position
                FROM ownership_snapshots
                WHERE season = %s AND gameweek = %s
                ORDER BY player_id, snapshot_at DESC
            )
            SELECT * FROM latest
            ORDER BY overall_ownership DESC
            LIMIT 15
        """
        template_players = self.execute_query(template_query, (self.CURRENT_SEASON, gameweek))

        # Get biggest risers
        risers_query = """
            WITH latest AS (
                SELECT DISTINCT ON (player_id)
                    player_id, player_name, net_transfers, overall_ownership
                FROM ownership_snapshots
                WHERE season = %s AND gameweek = %s AND net_transfers > 0
                ORDER BY player_id, snapshot_at DESC
            )
            SELECT * FROM latest
            ORDER BY net_transfers DESC
            LIMIT 10
        """
        risers = self.execute_query(risers_query, (self.CURRENT_SEASON, gameweek))

        # Get biggest fallers
        fallers_query = """
            WITH latest AS (
                SELECT DISTINCT ON (player_id)
                    player_id, player_name, net_transfers, overall_ownership
                FROM ownership_snapshots
                WHERE season = %s AND gameweek = %s AND net_transfers < 0
                ORDER BY player_id, snapshot_at DESC
            )
            SELECT * FROM latest
            ORDER BY net_transfers ASC
            LIMIT 10
        """
        fallers = self.execute_query(fallers_query, (self.CURRENT_SEASON, gameweek))

        # Get contrarian opportunities (low ownership, good recent form)
        # We'll join with player_gameweek_stats for form data
        contrarian_query = """
            SELECT
                o.player_id,
                o.player_name,
                o.overall_ownership,
                o.position,
                o.team_name,
                COALESCE(
                    (SELECT SUM(total_points)
                     FROM player_gameweek_stats pgs
                     WHERE pgs.player_name = o.player_name
                       AND pgs.season = o.season
                       AND pgs.gameweek BETWEEN o.gameweek - 5 AND o.gameweek - 1
                    ), 0
                ) as recent_points
            FROM (
                SELECT DISTINCT ON (player_id) *
                FROM ownership_snapshots
                WHERE season = %s AND gameweek = %s
                ORDER BY player_id, snapshot_at DESC
            ) o
            WHERE o.overall_ownership < 10
              AND o.overall_ownership > 0.5
            ORDER BY recent_points DESC
            LIMIT 10
        """
        contrarians = self.execute_query(contrarian_query, (self.CURRENT_SEASON, gameweek))

        # For captain data, we'll estimate from ownership (actual captain % needs live data)
        # Top 3 by ownership are usually top captain choices
        top_captains = template_players[:3] if len(template_players) >= 3 else template_players

        # Prepare herd metrics record
        metrics = {
            'top_captain_id': top_captains[0]['player_id'] if top_captains else None,
            'top_captain_name': top_captains[0]['player_name'] if top_captains else None,
            'top_captain_pct': float(top_captains[0]['overall_ownership']) if top_captains else 0,
            'second_captain_id': top_captains[1]['player_id'] if len(top_captains) > 1 else None,
            'second_captain_name': top_captains[1]['player_name'] if len(top_captains) > 1 else None,
            'second_captain_pct': float(top_captains[1]['overall_ownership']) if len(top_captains) > 1 else 0,
            'third_captain_id': top_captains[2]['player_id'] if len(top_captains) > 2 else None,
            'third_captain_name': top_captains[2]['player_name'] if len(top_captains) > 2 else None,
            'third_captain_pct': float(top_captains[2]['overall_ownership']) if len(top_captains) > 2 else 0,
            'template_players': template_players,
            'biggest_risers': risers,
            'biggest_fallers': fallers,
            'contrarian_picks': contrarians
        }

        # Store in database
        insert_query = """
            INSERT INTO herd_metrics (
                season, gameweek,
                top_captain_id, top_captain_name, top_captain_pct,
                second_captain_id, second_captain_name, second_captain_pct,
                third_captain_id, third_captain_name, third_captain_pct,
                template_players, biggest_risers, biggest_fallers, contrarian_picks
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (season, gameweek)
            DO UPDATE SET
                top_captain_id = EXCLUDED.top_captain_id,
                top_captain_name = EXCLUDED.top_captain_name,
                top_captain_pct = EXCLUDED.top_captain_pct,
                second_captain_id = EXCLUDED.second_captain_id,
                second_captain_name = EXCLUDED.second_captain_name,
                second_captain_pct = EXCLUDED.second_captain_pct,
                third_captain_id = EXCLUDED.third_captain_id,
                third_captain_name = EXCLUDED.third_captain_name,
                third_captain_pct = EXCLUDED.third_captain_pct,
                template_players = EXCLUDED.template_players,
                biggest_risers = EXCLUDED.biggest_risers,
                biggest_fallers = EXCLUDED.biggest_fallers,
                contrarian_picks = EXCLUDED.contrarian_picks,
                calculated_at = NOW()
        """

        self.execute_write(insert_query, (
            self.CURRENT_SEASON,
            gameweek,
            metrics['top_captain_id'],
            metrics['top_captain_name'],
            metrics['top_captain_pct'],
            metrics['second_captain_id'],
            metrics['second_captain_name'],
            metrics['second_captain_pct'],
            metrics['third_captain_id'],
            metrics['third_captain_name'],
            metrics['third_captain_pct'],
            json.dumps(metrics['template_players'], cls=DecimalEncoder),
            json.dumps(metrics['biggest_risers'], cls=DecimalEncoder),
            json.dumps(metrics['biggest_fallers'], cls=DecimalEncoder),
            json.dumps(metrics['contrarian_picks'], cls=DecimalEncoder)
        ))

        logger.info(f"Herd metrics calculated and stored for GW{gameweek}")
        return metrics

    # =========================================================================
    # QUERY METHODS
    # =========================================================================

    def get_current_metrics(self, gameweek: int = None) -> Optional[Dict]:
        """Get the latest herd metrics for a gameweek"""
        if gameweek is None:
            # Get current gameweek from FPL API
            gw = self.fpl_client.get_current_gameweek()
            gameweek = gw if gw else 1

        query = """
            SELECT * FROM herd_metrics
            WHERE season = %s AND gameweek = %s
        """
        results = self.execute_query(query, (self.CURRENT_SEASON, gameweek))

        if not results:
            return None

        metrics = results[0]
        # Parse JSON fields
        for field in ['template_players', 'biggest_risers', 'biggest_fallers', 'contrarian_picks']:
            if metrics.get(field):
                if isinstance(metrics[field], str):
                    metrics[field] = json.loads(metrics[field])

        return metrics

    def identify_template_players(self, gameweek: int) -> List[Dict]:
        """Get the current template squad (top 15 by ownership)"""
        query = """
            WITH latest AS (
                SELECT DISTINCT ON (player_id)
                    player_id, player_name, team_name, position, overall_ownership
                FROM ownership_snapshots
                WHERE season = %s AND gameweek = %s
                ORDER BY player_id, snapshot_at DESC
            )
            SELECT * FROM latest
            ORDER BY overall_ownership DESC
            LIMIT 15
        """
        return self.execute_query(query, (self.CURRENT_SEASON, gameweek))

    def identify_captain_favorites(self, gameweek: int) -> List[Dict]:
        """Get top captain choices based on ownership"""
        metrics = self.get_current_metrics(gameweek)
        if not metrics:
            return []

        return [
            {'id': metrics['top_captain_id'], 'name': metrics['top_captain_name'], 'pct': metrics['top_captain_pct']},
            {'id': metrics['second_captain_id'], 'name': metrics['second_captain_name'], 'pct': metrics['second_captain_pct']},
            {'id': metrics['third_captain_id'], 'name': metrics['third_captain_name'], 'pct': metrics['third_captain_pct']}
        ]

    def get_rising_players(self, gameweek: int, limit: int = 5) -> List[Dict]:
        """Get players with highest positive net transfers.

        ownership_snapshots can contain multiple snapshots per (player, GW)
        captured at different snapshot_at times. Dedup to the latest snapshot
        per player so a player doesn't appear in the list twice.
        """
        query = """
            WITH latest AS (
                SELECT DISTINCT ON (player_id)
                    player_id, player_name, team_name, position,
                    net_transfers, overall_ownership
                FROM ownership_snapshots
                WHERE season = %s AND gameweek = %s AND net_transfers > 0
                ORDER BY player_id, snapshot_at DESC
            )
            SELECT * FROM latest
            ORDER BY net_transfers DESC
            LIMIT %s
        """
        return self.execute_query(query, (self.CURRENT_SEASON, gameweek, limit))

    def get_falling_players(self, gameweek: int, limit: int = 5) -> List[Dict]:
        """Get players with highest negative net transfers.

        ownership_snapshots can contain multiple snapshots per (player, GW)
        captured at different snapshot_at times. Dedup to the latest snapshot
        per player so a player doesn't appear in the list twice.
        """
        query = """
            WITH latest AS (
                SELECT DISTINCT ON (player_id)
                    player_id, player_name, team_name, position,
                    net_transfers, overall_ownership
                FROM ownership_snapshots
                WHERE season = %s AND gameweek = %s AND net_transfers < 0
                ORDER BY player_id, snapshot_at DESC
            )
            SELECT * FROM latest
            ORDER BY net_transfers ASC
            LIMIT %s
        """
        return self.execute_query(query, (self.CURRENT_SEASON, gameweek, limit))

    def compute_transfer_anomalies(
        self,
        player_ids: List[int],
        gameweek: int,
        season: Optional[str] = None,
        lookback: Optional[int] = None,
    ) -> Dict[int, Dict]:
        """
        Wave 2c (Priority 6) — per-player transfer-out anomaly z-score.

        For each player_id, compares transfers_out at `gameweek` against the
        mean/stdev of their own transfers_out across the prior `lookback`
        gameweeks. Returns {player_id: {anomaly_score, current, baseline_avg,
        baseline_n}}.

          anomaly_score = (current - baseline_avg) / baseline_stdev

        anomaly_score is None when there isn't enough baseline history
        (< ANOMALY_MIN_BASELINE prior GWs) — caller should fall back to a flat
        threshold for those (e.g. first GWs of a season). Only positive
        anomalies are meaningful here; a large negative delta usually means a
        previously-sold player being re-bought, which is not a panic signal.

        Uses the latest snapshot per (player, gw) — ownership_snapshots holds
        multiple cumulative captures per GW, so we take the final one.
        """
        season = season or self.CURRENT_SEASON
        lookback = lookback or self.ANOMALY_LOOKBACK
        if not player_ids:
            return {}

        rows = self.execute_query(
            """
            SELECT DISTINCT ON (player_id, gameweek)
                player_id, gameweek, transfers_out
            FROM ownership_snapshots
            WHERE season = %s
              AND gameweek BETWEEN %s AND %s
              AND player_id = ANY(%s)
            ORDER BY player_id, gameweek, snapshot_at DESC
            """,
            (season, gameweek - lookback, gameweek, list(player_ids)),
        )

        # Index transfers_out by (player_id, gw)
        by_player: Dict[int, Dict[int, float]] = {}
        for r in rows:
            by_player.setdefault(r['player_id'], {})[r['gameweek']] = float(r['transfers_out'] or 0)

        result: Dict[int, Dict] = {}
        for pid in player_ids:
            gw_map = by_player.get(pid, {})
            current = gw_map.get(gameweek)
            baseline = [gw_map[g] for g in range(gameweek - lookback, gameweek) if g in gw_map]

            entry = {
                'anomaly_score': None,
                'current': current,
                'baseline_avg': None,
                'baseline_n': len(baseline),
            }
            if current is not None and len(baseline) >= self.ANOMALY_MIN_BASELINE:
                avg = statistics.mean(baseline)
                entry['baseline_avg'] = avg
                stdev = statistics.stdev(baseline) if len(baseline) >= 2 else 0.0
                if stdev > 0:
                    entry['anomaly_score'] = (current - avg) / stdev
                elif current > avg:
                    # Zero variance but a jump above the flat baseline — treat
                    # as a strong anomaly rather than dividing by zero.
                    entry['anomaly_score'] = float(self.ANOMALY_THRESHOLD + 1.0)
                else:
                    entry['anomaly_score'] = 0.0
            result[pid] = entry

        return result

    def classify_falling_players(
        self,
        gameweek: int,
        season: Optional[str] = None,
        limit: int = 5,
        high_ownership_threshold: float = 60.0,
        min_press_conf_confidence: float = 0.6,
    ) -> List[Dict]:
        """
        Wave 1c/1d — categorize high-volume sellers so consumers can tell
        a panic sell from EO management from a justified injury exit.

        Categories:
          injury_confirmed   press conf signal: injured or suspended
          injury_doubt       press conf signal: doubt
          template_management  ownership > threshold AND no injury signal
                               (Wave 1d: high-EO sells aren't panic, they're
                                effective-ownership management)
          knee_jerk          high transfers out that ARE an anomaly vs the
                             player's own baseline (Wave 2c) — or no baseline
                             yet (flat fallback)
          routine_churn      high absolute transfers out but NORMAL for this
                             player (Wave 2c) — not a panic signal

        Each result row carries the original falling-player fields plus
        'category', 'category_reason', 'press_conf_signal' (dict or None),
        and 'anomaly_score' (float or None) for downstream consumers/AI.
        """
        season = season or self.CURRENT_SEASON
        fallers = self.get_falling_players(gameweek, limit)
        if not fallers:
            return []

        # Wave 1c — fetch press conf signals for this GW
        press_signals: Dict[str, Dict] = {}
        try:
            from services.press_conferences import get_press_conference_service
            pc_svc = get_press_conference_service()
            press_signals = pc_svc.get_signals(
                gameweek, season, min_confidence=min_press_conf_confidence
            )
        except Exception as e:
            logger.warning(f"press_conf fetch in classify_falling_players failed: {e}")

        # Bridge press_conf player_name → element_id via shared name_bridge
        # utility. The naive token-overlap pattern previously matched
        # 'Bruno G.' (Guimarães) press_conf to 'Bruno Fernandes' via the
        # shared 'bruno' first-name token; the utility enforces exact web/
        # full name matches first, then surname-anchored fallback.
        pid_to_signal: Dict[int, Dict] = {}
        if press_signals:
            try:
                from services.name_bridge import press_name_matches_element
                bootstrap = self.fpl_client.get_bootstrap_static() or {}
                for player_name, sig in press_signals.items():
                    for e in bootstrap.get('elements', []):
                        if press_name_matches_element(player_name, e):
                            pid_to_signal[e['id']] = sig
                            break
            except Exception as e:
                logger.warning(f"bootstrap bridge in classify_falling_players failed: {e}")

        # Wave 2c — anomaly scores for all fallers in one batch query
        anomalies = self.compute_transfer_anomalies(
            [p.get('player_id') for p in fallers if p.get('player_id')],
            gameweek,
            season,
        )

        classified: List[Dict] = []
        for p in fallers:
            pid = p.get('player_id')
            ownership = float(p.get('overall_ownership') or 0)
            sig = pid_to_signal.get(pid)
            anomaly = anomalies.get(pid, {})
            anomaly_score = anomaly.get('anomaly_score')

            category = 'knee_jerk'
            reason = 'No clear catalyst'

            if sig:
                sig_type = sig.get('signal')
                if sig_type in ('injured', 'suspended'):
                    category = 'injury_confirmed'
                    reason = sig.get('quote') or f"Press conf: {sig_type}"
                elif sig_type == 'doubt':
                    category = 'injury_doubt'
                    reason = sig.get('quote') or "Press conf: doubt"
                elif ownership > high_ownership_threshold:
                    category = 'template_management'
                    reason = f"{ownership:.1f}% owned — likely EO management"
            elif ownership > high_ownership_threshold:
                category = 'template_management'
                reason = f"{ownership:.1f}% owned — likely EO management, not panic"

            # Wave 2c — refine the no-catalyst bucket using the player's own
            # transfer baseline. A big absolute outflow that's NORMAL for this
            # player is routine churn, not a knee-jerk. A genuine spike vs
            # baseline stays knee_jerk and gets a quantified reason.
            if category == 'knee_jerk':
                if anomaly_score is not None:
                    if anomaly_score >= self.ANOMALY_THRESHOLD:
                        ratio = ''
                        avg = anomaly.get('baseline_avg')
                        cur = anomaly.get('current')
                        if avg and avg > 0 and cur is not None:
                            ratio = f" ({cur / avg:.1f}× normal volume)"
                        reason = f"Transfer-out spike: {anomaly_score:.1f}σ above baseline{ratio}"
                    else:
                        category = 'routine_churn'
                        reason = (
                            f"High volume but normal for this player "
                            f"({anomaly_score:.1f}σ vs baseline)"
                        )
                # anomaly_score None → insufficient baseline → keep knee_jerk
                # (flat fallback, e.g. early-season GWs)

            classified.append({
                **p,
                'category': category,
                'category_reason': reason,
                'press_conf_signal': sig,
                'anomaly_score': anomaly_score,
            })

        return classified

    def find_contrarian_opportunities(self, gameweek: int, max_ownership: float = 10.0) -> List[Dict]:
        """Find low-owned players with good recent form"""
        metrics = self.get_current_metrics(gameweek)
        if metrics and metrics.get('contrarian_picks'):
            return metrics['contrarian_picks']

        # Fallback query if no pre-calculated metrics
        query = """
            WITH latest AS (
                SELECT DISTINCT ON (player_id)
                    player_id, player_name, team_name, position, overall_ownership
                FROM ownership_snapshots
                WHERE season = %s AND gameweek = %s
                ORDER BY player_id, snapshot_at DESC
            )
            SELECT * FROM latest
            WHERE overall_ownership < %s
              AND overall_ownership > 0.5
            ORDER BY overall_ownership DESC
            LIMIT 10
        """
        return self.execute_query(query, (self.CURRENT_SEASON, gameweek, max_ownership))

    def get_player_ownership_history(self, player_id: int, last_n_gw: int = 10) -> List[Dict]:
        """Get ownership history for a specific player"""
        query = """
            SELECT DISTINCT ON (gameweek)
                gameweek, overall_ownership, net_transfers, transfers_in, transfers_out
            FROM ownership_snapshots
            WHERE season = %s AND player_id = %s
            ORDER BY gameweek DESC, snapshot_at DESC
            LIMIT %s
        """
        return self.execute_query(query, (self.CURRENT_SEASON, player_id, last_n_gw))

    def calculate_user_template_score(self, user_player_ids: List[int], gameweek: int) -> float:
        """
        Calculate how 'template' a user's squad is (0-1).
        1.0 = full template, 0.0 = all differentials
        """
        if not user_player_ids:
            return 0.0

        # Get template players
        template = self.identify_template_players(gameweek)
        template_ids = {p['player_id'] for p in template}

        # Count overlap
        overlap = len(set(user_player_ids) & template_ids)
        return overlap / len(template_ids)

    # =========================================================================
    # ANTI-TEMPLATE HEATMAP
    # =========================================================================

    def get_anti_template_analysis(self, user_player_ids: List[int] = None, gameweek: int = None) -> Dict:
        """
        Get comprehensive anti-template analysis for the heatmap.

        Returns:
        - template_players: Top players by ownership (crowded zone)
        - differentials: Low-owned players with good form (opportunity zone)
        - user_template_score: How template the user's squad is (0-100%)
        - user_in_template: Which of user's players are template
        - user_differentials: Which of user's players are differentials
        - rank_impact: Estimated rank swing potential
        """
        if gameweek is None:
            gw = self.fpl_client.get_current_gameweek()
            gameweek = gw if gw else 1

        # Get template players (top 15 by ownership)
        template_players = self.identify_template_players(gameweek)

        # Fallback to FPL API if no database data
        if not template_players:
            template_players = self._get_template_from_api()

        template_ids = {p['player_id'] for p in template_players}

        # Get differential opportunities (low owned, good form)
        # Use FPL API directly for form data since contrarian_picks may not have it
        differentials = self._get_differentials_with_form(gameweek)

        # Calculate user-specific data if provided
        user_template_score = 0
        user_in_template = []
        user_differentials = []
        user_mid_range = []
        user_template_ids = set()

        if user_player_ids:
            # Get ownership data for user's players
            user_ownership = self._get_players_ownership(user_player_ids, gameweek)

            for player in user_ownership:
                pid = player['player_id']
                ownership = float(player.get('overall_ownership', 0))

                if pid in template_ids:
                    user_in_template.append(player)
                    user_template_ids.add(pid)
                elif ownership < 10:
                    user_differentials.append(player)
                else:
                    user_mid_range.append(player)

            # Calculate template score (0-100%)
            # Based on how many template players (top 15) the user owns
            user_template_score = (len(user_in_template) / 15) * 100 if template_players else 0

        # Estimate rank impact
        rank_impact = self._estimate_rank_impact(user_template_score)

        return {
            'template_players': template_players[:10],
            'differentials': differentials[:10],
            'user_template_score': round(user_template_score, 1),
            'user_in_template': user_in_template,
            'user_differentials': user_differentials,
            'user_mid_range': user_mid_range,
            'user_template_ids': list(user_template_ids),
            'rank_impact': rank_impact,
            'thresholds': {
                'template': 20,
                'differential': 10
            }
        }

    def _get_template_from_api(self) -> List[Dict]:
        """Get template players (top 15 by ownership) from FPL API"""
        try:
            bootstrap = self.fpl_client.get_bootstrap_static()
            if not bootstrap:
                return []

            players = bootstrap.get('elements', [])
            teams = {t['id']: t for t in bootstrap.get('teams', [])}

            # Get all players with ownership data
            player_list = []
            for p in players:
                ownership = float(p.get('selected_by_percent', 0))
                if ownership > 0:
                    team = teams.get(p.get('team'), {})
                    player_list.append({
                        'player_id': p['id'],
                        'player_name': p.get('web_name', 'Unknown'),
                        'team_name': team.get('short_name', 'UNK'),
                        'position': {1: 'GKP', 2: 'DEF', 3: 'MID', 4: 'FWD'}.get(p.get('element_type'), 'UNK'),
                        'overall_ownership': ownership
                    })

            # Sort by ownership descending and return top 15
            player_list.sort(key=lambda x: x['overall_ownership'], reverse=True)
            return player_list[:15]

        except Exception as e:
            logger.error(f"Error getting template from API: {e}")
            return []

    def _get_differentials_with_form(self, gameweek: int) -> List[Dict]:
        """Get low-owned players with good form from FPL API"""
        try:
            bootstrap = self.fpl_client.get_bootstrap_static()
            if not bootstrap:
                return []

            players = bootstrap.get('elements', [])
            teams = {t['id']: t for t in bootstrap.get('teams', [])}

            # Filter for differentials: ownership < 10%, form > 3
            differentials = []
            for p in players:
                ownership = float(p.get('selected_by_percent', 0))
                form = float(p.get('form', 0))

                if 0.5 < ownership < 10 and form >= 3:
                    team = teams.get(p.get('team'), {})
                    differentials.append({
                        'player_id': p['id'],
                        'player_name': p.get('web_name', 'Unknown'),
                        'team_name': team.get('short_name', 'UNK'),
                        'position': {1: 'GKP', 2: 'DEF', 3: 'MID', 4: 'FWD'}.get(p.get('element_type'), 'UNK'),
                        'overall_ownership': ownership,
                        'form': form
                    })

            # Sort by form descending
            differentials.sort(key=lambda x: x['form'], reverse=True)
            return differentials[:15]

        except Exception as e:
            logger.error(f"Error getting differentials with form: {e}")
            return []

    def _get_players_ownership(self, player_ids: List[int], gameweek: int) -> List[Dict]:
        """Get ownership data for specific players"""
        if not player_ids:
            return []

        try:
            # Try to get from database first
            placeholders = ','.join(['%s'] * len(player_ids))
            query = f"""
                SELECT DISTINCT ON (player_id)
                    player_id, player_name, team_name, position, overall_ownership
                FROM ownership_snapshots
                WHERE season = %s AND gameweek = %s AND player_id IN ({placeholders})
                ORDER BY player_id, snapshot_at DESC
            """
            params = (self.CURRENT_SEASON, gameweek) + tuple(player_ids)
            results = self.execute_query(query, params)

            if results:
                return results

            # Fallback to FPL API if no database data
            bootstrap = self.fpl_client.get_bootstrap_static()
            if not bootstrap:
                return []

            players_map = {p['id']: p for p in bootstrap.get('elements', [])}
            teams = {t['id']: t for t in bootstrap.get('teams', [])}

            ownership_data = []
            for pid in player_ids:
                player = players_map.get(pid)
                if player:
                    team = teams.get(player.get('team'), {})
                    ownership_data.append({
                        'player_id': pid,
                        'player_name': player.get('web_name', 'Unknown'),
                        'team_name': team.get('short_name', 'UNK'),
                        'position': {1: 'GKP', 2: 'DEF', 3: 'MID', 4: 'FWD'}.get(player.get('element_type'), 'UNK'),
                        'overall_ownership': float(player.get('selected_by_percent', 0))
                    })

            return ownership_data

        except Exception as e:
            logger.error(f"Error getting players ownership: {e}")
            return []

    def _estimate_rank_impact(self, template_score: float) -> Dict:
        """Estimate rank swing potential based on template alignment"""
        if template_score >= 80:
            return {
                'level': 'low',
                'color': 'red',
                'message': 'Very template squad - minimal rank swing potential',
                'advice': 'Consider adding differentials for upside'
            }
        elif template_score >= 50:
            return {
                'level': 'medium',
                'color': 'yellow',
                'message': 'Balanced squad - moderate swing potential',
                'advice': 'Good balance of safety and upside'
            }
        elif template_score >= 20:
            return {
                'level': 'high',
                'color': 'green',
                'message': 'Differential-leaning - good swing potential',
                'advice': 'Your differentials can gain significant ranks when they deliver'
            }
        else:
            return {
                'level': 'very_high',
                'color': 'green',
                'message': 'Heavy differential squad - high risk/reward',
                'advice': 'High variance - big rank swings possible in either direction'
            }

    # =========================================================================
    # EO TIER CLASSIFICATION
    # =========================================================================

    def compute_eo(self, overall_ownership_pct: float, captain_pct: float) -> float:
        """
        Compute effective ownership (EO).
        EO = overall + captain_pct × (1 - overall/100)
        When captain_percentage is 0 and ownership > 20%, estimate captain_pct as overall * 0.5.
        """
        if captain_pct == 0 and overall_ownership_pct > 20:
            captain_pct = overall_ownership_pct * 0.5
        return overall_ownership_pct + captain_pct * (1 - overall_ownership_pct / 100)

    def get_eo_tier(self, eo_pct: float) -> str:
        """Classify EO% into Protective / Contested / Differential tier."""
        if eo_pct > 75:
            return 'Protective'
        elif eo_pct >= 35:
            return 'Contested'
        else:
            return 'Differential'

    def classify_squad_eo_exposure(
        self,
        squad_player_ids: List[int],
        gameweek: int,
        season: str
    ) -> Dict[int, Dict]:
        """
        Return EO tier for each player in the squad.
        Single DB query using DISTINCT ON (player_id).
        Returns {player_id: {eo: float, tier: str, ownership: float}}
        Missing players get {eo: None, tier: None}.
        """
        if not squad_player_ids:
            return {}

        result = {pid: {'eo': None, 'tier': None, 'ownership': None} for pid in squad_player_ids}

        try:
            placeholders = ','.join(['%s'] * len(squad_player_ids))
            query = f"""
                SELECT DISTINCT ON (player_id)
                    player_id,
                    overall_ownership,
                    COALESCE(captain_percentage, 0) AS captain_pct,
                    is_rising,
                    is_falling
                FROM ownership_snapshots
                WHERE season = %s
                  AND player_id IN ({placeholders})
                ORDER BY player_id, gameweek DESC, snapshot_at DESC
            """
            params = (season,) + tuple(squad_player_ids)
            rows = self.execute_query(query, params)

            for row in rows:
                pid = row['player_id']
                ownership = float(row['overall_ownership'] or 0)
                captain_pct = float(row['captain_pct'] or 0)
                eo = self.compute_eo(ownership, captain_pct)
                tier = self.get_eo_tier(eo)
                result[pid] = {
                    'eo': round(eo, 1),
                    'tier': tier,
                    'ownership': ownership,
                }

        except Exception as e:
            logger.warning(f"classify_squad_eo_exposure error: {e}")

        return result

    # =========================================================================
    # CONTEXT BUILDING FOR AI
    # =========================================================================

    def get_herd_context_for_ai(self, gameweek: int = None) -> str:
        """
        Build a formatted context string for the AI Scout prompt.
        """
        if gameweek is None:
            gw = self.fpl_client.get_current_gameweek()
            gameweek = gw if gw else 1

        metrics = self.get_current_metrics(gameweek)

        if not metrics:
            # Try to capture fresh data if none exists
            self.capture_ownership_snapshot(gameweek)
            self.calculate_herd_metrics(gameweek)
            metrics = self.get_current_metrics(gameweek)

        if not metrics:
            return "--- HERD PRESSURE DATA ---\nNo herd data available for this gameweek.\n---"

        # Format template players
        template_str = ", ".join([
            f"{p['player_name']} ({p['overall_ownership']:.1f}%)"
            for p in (metrics.get('template_players') or [])[:8]
        ])

        # Format risers
        risers_str = ", ".join([
            f"{p['player_name']} (+{p['net_transfers']//1000}k)"
            for p in (metrics.get('biggest_risers') or [])[:5]
        ])

        # Format fallers with Wave 1c/1d classification overlay so the AI sees
        # "knee-jerk vs template management vs injury" rather than raw deltas.
        # Falls back to the raw biggest_fallers line if classification errors.
        try:
            classified_fallers = self.classify_falling_players(
                gameweek, season=self.CURRENT_SEASON, limit=5
            )
        except Exception as e:
            logger.warning(f"classify_falling_players in AI context failed: {e}")
            classified_fallers = []

        if classified_fallers:
            fallers_lines = []
            for p in classified_fallers:
                net = (p.get('net_transfers') or 0) // 1000
                cat = p.get('category', 'knee_jerk')
                reason = (p.get('category_reason') or '').strip()
                # Trim long quotes so the prompt stays compact
                if len(reason) > 140:
                    reason = reason[:137] + '...'
                fallers_lines.append(
                    f"  - {p['player_name']} ({net}k) [{cat}]: {reason}"
                )
            fallers_block = "Falling Fast (big transfers out):\n" + "\n".join(fallers_lines)
        else:
            # Legacy fallback so prompt structure stays intact on classifier errors
            fallers_str = ", ".join([
                f"{p['player_name']} ({p['net_transfers']//1000}k)"
                for p in (metrics.get('biggest_fallers') or [])[:5]
            ])
            fallers_block = f"Falling Fast (big transfers out): {fallers_str}"

        # Format contrarians
        contrarian_str = ", ".join([
            f"{p['player_name']} ({p['overall_ownership']:.1f}%)"
            for p in (metrics.get('contrarian_picks') or [])[:5]
        ])

        context = f"""--- HERD PRESSURE (Crowd Behavior) ---
Top Captain Choices:
  1. {metrics.get('top_captain_name', 'Unknown')} ({metrics.get('top_captain_pct', 0):.1f}% ownership)
  2. {metrics.get('second_captain_name', 'Unknown')} ({metrics.get('second_captain_pct', 0):.1f}% ownership)
  3. {metrics.get('third_captain_name', 'Unknown')} ({metrics.get('third_captain_pct', 0):.1f}% ownership)

Template Squad (most owned): {template_str}

Rising Fast (big transfers in): {risers_str}

{fallers_block}

Contrarian Opportunities (low owned, good form): {contrarian_str}
---"""

        return context


# Convenience function for quick access
def get_herd_service() -> HerdPressureService:
    """Get a HerdPressureService instance"""
    return HerdPressureService()


# CLI for testing
if __name__ == "__main__":
    print("Testing Herd Pressure Service")
    print("=" * 50)

    service = HerdPressureService()

    # Get current gameweek
    gw = service.fpl_client.get_current_gameweek() or 1
    print(f"Current gameweek: {gw}")

    # Capture snapshot
    print(f"\nCapturing ownership snapshot for GW{gw}...")
    count = service.capture_ownership_snapshot(gw)
    print(f"Captured {count} players")

    # Calculate metrics
    print(f"\nCalculating herd metrics...")
    metrics = service.calculate_herd_metrics(gw)
    print(f"Top captain: {metrics.get('top_captain_name')} ({metrics.get('top_captain_pct')}%)")

    # Get AI context
    print("\n" + "=" * 50)
    print("AI Context:")
    print(service.get_herd_context_for_ai(gw))
