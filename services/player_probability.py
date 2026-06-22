"""
Player Probability Service
Computes empirical point distributions from historical player_gameweek_stats data.
No schema changes required — all computation from existing total_points arrays.
"""
import time
import logging
from typing import Dict, Optional

from services.season import get_current_season

logger = logging.getLogger(__name__)

# Module-level cache (5-min TTL)
_dist_cache: Dict[str, dict] = {}
_dist_cache_time: float = 0
_CACHE_TTL = 300  # 5 minutes


def _resolve_name(player_id: int) -> Optional[str]:
    """Resolve a player's web_name from bootstrap via their FPL element ID."""
    try:
        from scripts.fpl_api_client import FPLAPIClient
        bootstrap = FPLAPIClient().get_bootstrap_static()
        if not bootstrap:
            return None
        for p in bootstrap.get('elements', []):
            if p.get('id') == player_id:
                return p.get('web_name')
    except Exception as e:
        logger.warning(f"[player_probability] _resolve_name failed for {player_id}: {e}")
    return None


def get_player_distribution(player_id: int, n_games: int = 10, season: Optional[str] = None) -> Optional[dict]:
    """
    Compute an empirical point distribution for a player from their last N games.

    Returns:
        {
            'mean': float,          # expected points
            'std': float,           # volatility
            'floor': float,         # 10th percentile
            'ceiling': float,       # 90th percentile
            'p_blank': float,       # P(≤2 pts) — proportion of historical blanks
            'p_5plus': float,       # P(≥5 pts)
            'p_10plus': float,      # P(≥10 pts)
            'consistency': float,   # 0–100, higher = more consistent
            'sample_size': int,     # games used
            'points_array': list,   # raw values for Monte Carlo sampling
        }
    """
    web_name = _resolve_name(player_id)
    if not web_name:
        logger.warning(f"[player_probability] Could not resolve name for player_id={player_id}")
        return None
    return get_player_distribution_by_name(web_name, n_games, season)


def get_player_distribution_by_name(web_name: str, n_games: int = 10, season: Optional[str] = None) -> Optional[dict]:
    """Query historical points for a player by their web_name (the key in player_gameweek_stats)."""
    season = season or get_current_season()
    try:
        from services.db import execute
        rows = execute(
            """
            SELECT pgs.total_points
            FROM player_gameweek_stats pgs
            WHERE (
                pgs.player_name = %s
                OR pgs.player_name = (
                    SELECT first_name || ' ' || second_name
                    FROM players
                    WHERE web_name = %s
                    LIMIT 1
                )
            )
            AND pgs.season = %s
            ORDER BY pgs.gameweek DESC
            LIMIT %s
            """,
            (web_name, web_name, season, n_games)
        )

        if not rows:
            logger.warning(f"[player_probability] No rows found for '{web_name}' season={season}")
            return None

        points = [float(r['total_points']) for r in rows]
        return _compute_distribution(points)

    except Exception as e:
        logger.warning(f"[player_probability] Failed for '{web_name}': {e}")
        return None


def get_all_distributions(season: Optional[str] = None, n_games: int = 10) -> Dict[str, dict]:
    """
    Bulk fetch distributions for all players with at least 3 recorded games.
    Returns {player_name: distribution_dict}. Results are cached for 5 minutes.
    """
    season = season or get_current_season()
    global _dist_cache, _dist_cache_time

    now = time.time()
    if _dist_cache and now - _dist_cache_time < _CACHE_TTL:
        return _dist_cache

    try:
        from services.db import execute
        rows = execute(
            """
            SELECT player_name, total_points
            FROM (
                SELECT player_name, total_points,
                       ROW_NUMBER() OVER (PARTITION BY player_name ORDER BY gameweek DESC) AS rn
                FROM player_gameweek_stats
                WHERE season = %s
            ) ranked
            WHERE rn <= %s
            ORDER BY player_name, rn
            """,
            (season, n_games)
        )

        from collections import defaultdict
        grouped: Dict[str, list] = defaultdict(list)
        for row in rows:
            grouped[row['player_name']].append(float(row['total_points']))

        result = {}
        for name, points in grouped.items():
            if len(points) >= 3:
                dist = _compute_distribution(points)
                if dist:
                    result[name] = dist

        _dist_cache = result
        _dist_cache_time = now
        return result

    except Exception as e:
        logger.warning(f"[player_probability] Bulk fetch failed: {e}")
        return {}


def _compute_distribution(points: list) -> Optional[dict]:
    """Compute distribution statistics from a raw points array."""
    if not points:
        return None

    n = len(points)
    mean = sum(points) / n
    variance = sum((x - mean) ** 2 for x in points) / n
    std = variance ** 0.5

    sorted_pts = sorted(points)
    floor = _percentile(sorted_pts, 10)
    ceiling = _percentile(sorted_pts, 90)

    p_blank = sum(1 for x in points if x <= 2) / n
    p_5plus = sum(1 for x in points if x >= 5) / n
    p_10plus = sum(1 for x in points if x >= 10) / n

    # Consistency: 0-100 (higher = more consistent)
    # Based on inverse coefficient of variation, normalized
    if mean > 0 and std > 0:
        cv = std / mean  # coefficient of variation
        # cv=0 → consistency=100, cv=2+ → consistency≈0
        consistency = max(0.0, min(100.0, (1 - cv / 2) * 100))
    elif mean > 0:
        consistency = 100.0  # zero variance
    else:
        consistency = 0.0

    return {
        'mean': round(mean, 2),
        'std': round(std, 2),
        'floor': round(floor, 1),
        'ceiling': round(ceiling, 1),
        'p_blank': round(p_blank, 3),
        'p_5plus': round(p_5plus, 3),
        'p_10plus': round(p_10plus, 3),
        'consistency': round(consistency, 1),
        'sample_size': n,
        'points_array': points,
    }


def _percentile(sorted_data: list, pct: float) -> float:
    """Compute the p-th percentile from a sorted list."""
    if not sorted_data:
        return 0.0
    n = len(sorted_data)
    idx = (pct / 100) * (n - 1)
    lo = int(idx)
    hi = min(lo + 1, n - 1)
    frac = idx - lo
    return sorted_data[lo] + frac * (sorted_data[hi] - sorted_data[lo])
