"""
Mispricing Detection Service
Flags players producing above their ownership rank.
"""
import os
import psycopg2
import logging
import time
from typing import Dict, List, Optional, Set

from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)

# Module-level cache
_mp_cache: Dict = {}
_mp_cache_time: Dict = {}
MP_CACHE_TTL = 300  # 5 minutes


class MispricingService:
    """Detects players whose output rank exceeds their ownership rank"""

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

    def compute_mispricing_scores(
        self,
        gameweek: int,
        season: str,
        lookback_gws: int = 5
    ) -> List[Dict]:
        """
        Compute output vs ownership percentile ranks for all players.
        Uses PERCENT_RANK() window functions in PostgreSQL.
        """
        cache_key = f"mispricing_{gameweek}_{season}"
        now = time.time()
        if cache_key in _mp_cache and now - _mp_cache_time.get(cache_key, 0) < MP_CACHE_TTL:
            return _mp_cache[cache_key]

        try:
            query = """
                WITH output_scores AS (
                    SELECT
                        LOWER(TRIM(player_name)) AS name_key,
                        player_name,
                        SUM(
                            COALESCE(goals_scored, 0) * 6 +
                            COALESCE(assists, 0) * 3 +
                            COALESCE(big_chances_created, 0) * 1.5 +
                            COALESCE(key_passes, 0) * 0.5
                        ) AS output_score,
                        COUNT(*) AS games_played
                    FROM player_gameweek_stats
                    WHERE season = %s
                      AND gameweek > %s - %s
                      AND gameweek <= %s
                    GROUP BY LOWER(TRIM(player_name)), player_name
                    HAVING COUNT(*) >= 2
                ),
                ownership_data AS (
                    SELECT DISTINCT ON (player_id)
                        player_id,
                        LOWER(TRIM(player_name)) AS name_key,
                        overall_ownership
                    FROM ownership_snapshots
                    WHERE season = %s AND gameweek <= %s
                    ORDER BY player_id, gameweek DESC
                ),
                ranked AS (
                    SELECT
                        ow.player_id,
                        o.player_name,
                        ow.overall_ownership,
                        o.output_score,
                        o.games_played,
                        PERCENT_RANK() OVER (ORDER BY o.output_score) AS output_pct,
                        PERCENT_RANK() OVER (ORDER BY ow.overall_ownership) AS ownership_pct
                    FROM output_scores o
                    JOIN ownership_data ow ON o.name_key = ow.name_key
                    WHERE ow.overall_ownership IS NOT NULL
                )
                SELECT
                    player_id,
                    player_name,
                    overall_ownership,
                    output_score,
                    games_played,
                    ROUND(output_pct * 100)::INTEGER AS output_pct,
                    ROUND(ownership_pct * 100)::INTEGER AS ownership_pct,
                    ROUND((output_pct - ownership_pct) * 100)::INTEGER AS mispricing_score,
                    (
                        ROUND(output_pct * 100)::INTEGER >= 70 AND
                        ROUND(ownership_pct * 100)::INTEGER <= 50 AND
                        ROUND((output_pct - ownership_pct) * 100)::INTEGER >= 20
                    ) AS is_mispriced
                FROM ranked
                ORDER BY ROUND((output_pct - ownership_pct) * 100)::INTEGER DESC
            """
            results = self.execute_query(query, (
                season, gameweek, lookback_gws, gameweek,
                season, gameweek
            ))

            _mp_cache[cache_key] = results
            _mp_cache_time[cache_key] = now
            return results

        except Exception as e:
            logger.warning(f"compute_mispricing_scores error: {e}")
            return []

    def get_mispriced_players(self, gameweek: int, season: str, limit: int = 10) -> List[Dict]:
        """Return only players flagged as mispriced, top N by mispricing score."""
        all_scores = self.compute_mispricing_scores(gameweek, season)
        mispriced = [p for p in all_scores if p.get('is_mispriced')]
        return mispriced[:limit]

    def get_mispriced_player_ids(self, gameweek: int, season: str) -> Set[int]:
        """Return set of player_ids that are currently mispriced."""
        mispriced = self.get_mispriced_players(gameweek, season, limit=50)
        return {p['player_id'] for p in mispriced if p.get('player_id')}


_instance: Optional[MispricingService] = None


def get_mispricing_service() -> MispricingService:
    global _instance
    if _instance is None:
        _instance = MispricingService()
    return _instance
