"""
Mispricing Detection Service
Flags players producing above their ownership rank.

Wave 1 changes:
  - Fix join: player_gameweek_stats.player_name ("Aaron Ramsey") and
    ownership_snapshots.player_name ("A.Ramsey") use different formats.
    Bridge via FPL bootstrap (element_id → full_name) in Python instead of
    a broken LOWER(TRIM()) SQL join. This restores the service from its
    previously-silent zero-rows state.
  - Wave 1a: enrich with penalty_taker info; primary PK takers get a
    relaxed mispricing threshold so they surface even when borderline.
  - Wave 1e: minutes-played filter so cameo-only players don't surface
    on a few sub appearances.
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

# Base mispricing thresholds
BASE_OUTPUT_PCT = 70
BASE_OWNERSHIP_PCT = 50
BASE_MISPRICING_MIN = 20

# PK-aware relaxation. A primary penalty taker who is otherwise borderline
# (65th-pct output, ≤50% ownership, ≥15 mispricing score) becomes a flagged
# mispriced opportunity because their floor is structurally higher.
PK_PRIMARY_OUTPUT_PCT = 65
PK_PRIMARY_MISPRICING_MIN = 15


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
        lookback_gws: int = 5,
        min_avg_minutes: float = 45.0,
    ) -> List[Dict]:
        """
        Compute output vs ownership percentile ranks for all players.

        min_avg_minutes filters out cameo-only players: a player must have
        averaged at least this many minutes per appearance across the
        lookback window. Default 45 ≈ "more than half a game on average."
        """
        cache_key = f"mispricing_{gameweek}_{season}_{lookback_gws}_{min_avg_minutes}"
        now = time.time()
        if cache_key in _mp_cache and now - _mp_cache_time.get(cache_key, 0) < MP_CACHE_TTL:
            return _mp_cache[cache_key]

        try:
            output_rows = self.execute_query(
                """
                SELECT
                    LOWER(TRIM(player_name)) AS name_key,
                    player_name,
                    SUM(
                        COALESCE(goals_scored, 0) * 6 +
                        COALESCE(assists, 0) * 3 +
                        COALESCE(big_chances_created, 0) * 1.5 +
                        COALESCE(key_passes, 0) * 0.5
                    ) AS output_score,
                    SUM(COALESCE(minutes, 0)) AS total_minutes,
                    COUNT(*) AS games_played
                FROM player_gameweek_stats
                WHERE season = %s
                  AND gameweek > %s - %s
                  AND gameweek <= %s
                GROUP BY LOWER(TRIM(player_name)), player_name
                HAVING COUNT(*) >= 2
                   AND SUM(COALESCE(minutes, 0)) >= COUNT(*) * %s
                """,
                (season, gameweek, lookback_gws, gameweek, min_avg_minutes),
            )

            ownership_rows = self.execute_query(
                """
                SELECT DISTINCT ON (player_id)
                    player_id,
                    overall_ownership
                FROM ownership_snapshots
                WHERE season = %s AND gameweek <= %s
                ORDER BY player_id, gameweek DESC, snapshot_at DESC
                """,
                (season, gameweek),
            )

            results = self._merge_and_rank(output_rows, ownership_rows)
            results = self._enrich_with_penalty_takers(results, season)

            _mp_cache[cache_key] = results
            _mp_cache_time[cache_key] = now
            return results

        except Exception as e:
            logger.warning(f"compute_mispricing_scores error: {e}")
            return []

    def _merge_and_rank(
        self,
        output_rows: List[Dict],
        ownership_rows: List[Dict],
    ) -> List[Dict]:
        """
        Merge output_scores (keyed by full name) with ownership (keyed by
        element_id) via the FPL bootstrap as bridge, then compute percentile
        ranks within the surviving universe.
        """
        if not output_rows or not ownership_rows:
            return []

        # Bridge: element_id → full_name (first + ' ' + second)
        try:
            from scripts.fpl_api_client import FPLAPIClient
            bootstrap = FPLAPIClient().get_bootstrap_static() or {}
        except Exception as e:
            logger.warning(f"bootstrap fetch for bridge failed: {e}")
            return []

        id_to_name_key: Dict[int, str] = {}
        for p in bootstrap.get('elements', []):
            full_name = f"{p.get('first_name', '')} {p.get('second_name', '')}".strip()
            if full_name:
                id_to_name_key[p['id']] = full_name.lower().strip()

        # Index output_rows by name_key for O(1) merge
        output_by_key = {r['name_key']: r for r in output_rows}

        merged: List[Dict] = []
        for ow in ownership_rows:
            if ow.get('overall_ownership') is None:
                continue
            element_id = ow['player_id']
            name_key = id_to_name_key.get(element_id)
            if not name_key:
                continue
            o = output_by_key.get(name_key)
            if not o:
                continue
            merged.append({
                'player_id': element_id,
                'player_name': o['player_name'],
                'overall_ownership': ow['overall_ownership'],
                'output_score': float(o['output_score'] or 0),
                'total_minutes': int(o['total_minutes'] or 0),
                'games_played': int(o['games_played'] or 0),
            })

        if not merged:
            return []

        # Percentile ranks within the merged universe (PostgreSQL PERCENT_RANK
        # semantics: rank-1 / N-1, ties share rank)
        merged.sort(key=lambda r: r['output_score'])
        n = len(merged)
        for i, r in enumerate(merged):
            r['output_pct'] = round((i / (n - 1) * 100) if n > 1 else 0)

        merged.sort(key=lambda r: r['overall_ownership'])
        for i, r in enumerate(merged):
            r['ownership_pct'] = round((i / (n - 1) * 100) if n > 1 else 0)

        for r in merged:
            r['mispricing_score'] = r['output_pct'] - r['ownership_pct']
            r['minutes_pct'] = (
                round(r['total_minutes'] / (r['games_played'] * 90.0) * 100)
                if r['games_played'] > 0 else 0
            )
            r['is_mispriced'] = (
                r['output_pct'] >= BASE_OUTPUT_PCT
                and r['ownership_pct'] <= BASE_OWNERSHIP_PCT
                and r['mispricing_score'] >= BASE_MISPRICING_MIN
            )

        merged.sort(key=lambda r: r['mispricing_score'], reverse=True)
        return merged

    def _enrich_with_penalty_takers(self, results: List[Dict], season: str) -> List[Dict]:
        """
        Attach is_penalty_taker + pk_priority. Primary PK takers meeting the
        relaxed threshold get promoted to is_mispriced=True.
        Fails open: PK lookup error → is_penalty_taker=False, base flags stand.
        """
        if not results:
            return results

        pk_map: Dict[str, int] = {}
        web_name_map: Dict[int, str] = {}

        try:
            pk_rows = self.execute_query(
                "SELECT player_name, priority FROM penalty_takers WHERE season = %s",
                (season,)
            )
            pk_map = {
                (r['player_name'] or '').lower(): r['priority']
                for r in pk_rows
                if r.get('player_name')
            }
        except Exception as e:
            logger.warning(f"penalty_takers fetch failed: {e}")

        if pk_map:
            try:
                from scripts.fpl_api_client import FPLAPIClient
                bootstrap = FPLAPIClient().get_bootstrap_static() or {}
                web_name_map = {
                    p['id']: (p.get('web_name') or '').lower()
                    for p in bootstrap.get('elements', [])
                }
            except Exception as e:
                logger.warning(f"bootstrap fetch for PK matching failed: {e}")

        for r in results:
            pk_priority: Optional[int] = None
            if pk_map and web_name_map:
                web_name = web_name_map.get(r.get('player_id'), '')
                if web_name:
                    web_tokens = set(web_name.split())
                    for pk_name, priority in pk_map.items():
                        if web_tokens & set(pk_name.split()):
                            pk_priority = priority
                            break

            r['is_penalty_taker'] = pk_priority is not None
            r['pk_priority'] = pk_priority
            r['pk_relaxed_threshold'] = False

            if (
                pk_priority == 1
                and not r.get('is_mispriced')
                and r.get('output_pct', 0) >= PK_PRIMARY_OUTPUT_PCT
                and r.get('ownership_pct', 100) <= BASE_OWNERSHIP_PCT
                and r.get('mispricing_score', 0) >= PK_PRIMARY_MISPRICING_MIN
            ):
                r['is_mispriced'] = True
                r['pk_relaxed_threshold'] = True

        return results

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
