"""
Prediction Feedback Service
Captures pre-GW prediction snapshots, scores them against actuals,
and provides dashboard queries for accuracy analysis.

Follows subscription_service.py pattern (psycopg2 direct, singleton).
"""
import os
import psycopg2
import psycopg2.extras
from typing import Dict, List, Optional
import logging

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

POSITIONS_MAP = {1: 'GKP', 2: 'DEF', 3: 'MID', 4: 'FWD'}


def _price_tier(price: float) -> str:
    if price < 6.0:
        return 'budget'
    elif price <= 9.0:
        return 'mid'
    else:
        return 'premium'


def _fdr_multiplier(fdr: int) -> float:
    """Same multipliers as transfer_recommendations.py:565-571"""
    if fdr <= 2:
        return 1.3
    elif fdr == 3:
        return 1.0
    else:
        return 0.75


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
            if form <= 0:
                continue

            team_id = player.get('team')
            player_fixtures = team_fixtures.get(team_id, [])
            if not player_fixtures:
                continue

            ppg = form
            predicted_total = 0.0
            is_dgw = len(player_fixtures) > 1

            for fdr in player_fixtures:
                mult = _fdr_multiplier(fdr)
                predicted_total += ppg * mult

            # DGW fatigue factor (same as transfer_recommendations.py)
            if is_dgw:
                games = len(player_fixtures)
                dgw_multiplier = 1 + (games - 1) * 0.85
                predicted_total = ppg * _fdr_multiplier(player_fixtures[0]) * dgw_multiplier

            price = float(player.get('now_cost', 0)) / 10.0
            position = POSITIONS_MAP.get(player.get('element_type'), '???')
            primary_fdr = player_fixtures[0] if player_fixtures else 3

            rows.append((
                season, gameweek, player['id'], player.get('web_name', ''),
                position, round(predicted_total, 2), form, price,
                primary_fdr, _fdr_multiplier(primary_fdr), is_dgw, 'ppg_x_fdr'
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
                    fdr_multiplier, is_dgw, prediction_method)
                   VALUES %s
                   ON CONFLICT (season, gameweek, player_id, prediction_method)
                   DO UPDATE SET
                     predicted_points = EXCLUDED.predicted_points,
                     form_value = EXCLUDED.form_value,
                     price = EXCLUDED.price,
                     next_fixture_fdr = EXCLUDED.next_fixture_fdr,
                     fdr_multiplier = EXCLUDED.fdr_multiplier,
                     is_dgw = EXCLUDED.is_dgw,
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
            SELECT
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
            JOIN player_gameweek_stats pgs
                ON pgs.player_id = ps.player_id
                AND pgs.gameweek = ps.gameweek
                AND pgs.season = ps.season
            WHERE ps.season = %s
              AND ps.gameweek = %s
              AND ps.prediction_method = 'ppg_x_fdr'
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


# Singleton
_instance = None

def get_prediction_feedback_service() -> PredictionFeedbackService:
    global _instance
    if _instance is None:
        _instance = PredictionFeedbackService()
    return _instance
