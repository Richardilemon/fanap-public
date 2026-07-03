"""
FPL Data Service - Database queries for Flask app
Extracted from app.py, no Streamlit dependencies
"""
import os
import psycopg2
from psycopg2 import pool
from functools import lru_cache
from dotenv import load_dotenv
import time
import threading
import logging
import requests
from datetime import datetime, timedelta

from services.season import get_current_season

load_dotenv()

# Set up logging
logger = logging.getLogger(__name__)

# Global connection pool
_connection_pool = None
_pool_lock = threading.Lock()

# SSL error patterns that should trigger retry
SSL_ERROR_PATTERNS = [
    'SSL connection has been closed',
    'SSL SYSCALL error',
    'EOF detected',
    'connection has been closed unexpectedly',
    'server closed the connection unexpectedly',
    'could not connect to server',
    'connection refused',
    'Connection timed out',
]


def is_retriable_error(error_msg: str) -> bool:
    """Check if an error message indicates a retriable connection error"""
    error_str = str(error_msg).lower()
    return any(pattern.lower() in error_str for pattern in SSL_ERROR_PATTERNS)

# Query result cache
_query_cache = {}
_query_cache_time = {}

# Cache TTL in seconds
QUERY_CACHE_TTL = {
    'current_gameweek': 60,  # 1 minute
    'next_deadline': 60,
    'league_leaders': 300,  # 5 minutes
    'all_teams': 300,
    'fpl_bootstrap': 300,   # 5 minutes
    'fpl_fixtures': 60,     # 1 minute (live matchday data)
    'default': 30
}


def get_query_cache(key: str):
    """Get cached query result if not expired"""
    if key in _query_cache and key in _query_cache_time:
        cache_type = key.split(':')[0]
        ttl = QUERY_CACHE_TTL.get(cache_type, QUERY_CACHE_TTL['default'])
        if datetime.now() - _query_cache_time[key] < timedelta(seconds=ttl):
            return _query_cache[key]
    return None


def set_query_cache(key: str, value):
    """Set query result in cache"""
    _query_cache[key] = value
    _query_cache_time[key] = datetime.now()


def get_connection_pool(force_new=False, max_retries=3):
    """Get or create the connection pool with retry logic for Neon wake-up"""
    global _connection_pool

    with _pool_lock:
        if _connection_pool is None or force_new:
            if _connection_pool is not None:
                try:
                    _connection_pool.closeall()
                except Exception:
                    pass

            database_url = os.getenv("DATABASE_URL")
            if not database_url:
                raise ValueError("DATABASE_URL not found in environment")

            last_error = None
            for attempt in range(max_retries):
                try:
                    _connection_pool = pool.ThreadedConnectionPool(
                        minconn=1,
                        maxconn=10,
                        dsn=database_url,
                        sslmode='require',
                        connect_timeout=10
                    )
                    logger.info(f"Database connection pool created successfully (attempt {attempt + 1})")
                    break
                except psycopg2.OperationalError as e:
                    last_error = e
                    if attempt < max_retries - 1 and is_retriable_error(str(e)):
                        wait_time = (2 ** attempt) + 0.5  # Exponential backoff: 1.5s, 2.5s, 4.5s
                        logger.warning(f"Database connection failed (attempt {attempt + 1}/{max_retries}): {e}. Retrying in {wait_time}s...")
                        time.sleep(wait_time)
                    else:
                        raise
            else:
                # All retries exhausted
                raise last_error

    return _connection_pool


class FPLDataService:
    """Service class for FPL database operations"""

    CURRENT_SEASON = get_current_season()

    def __init__(self):
        self.database_url = os.getenv("DATABASE_URL")
        if not self.database_url:
            raise ValueError("DATABASE_URL not found in environment")
        self._pool = get_connection_pool()

    def get_connection(self):
        """Get a connection from the pool"""
        return self._pool.getconn()

    def return_connection(self, conn):
        """Return a connection to the pool"""
        # End the transaction psycopg2 implicitly opened on the first
        # statement. A failed query would otherwise poison the pooled
        # connection ("current transaction is aborted" for the next
        # borrower); a successful read would sit idle-in-transaction.
        try:
            conn.rollback()
        except Exception:
            logger.warning("rollback before pool return failed", exc_info=True)
        self._pool.putconn(conn)

    def execute_query(self, query, params=None, retry=True):
        """Execute SQL query and return list of dicts, with retry on stale connection"""
        conn = None
        cursor = None
        try:
            conn = self.get_connection()
            cursor = conn.cursor()
            cursor.execute(query, params or ())
            columns = [desc[0] for desc in cursor.description]
            results = [dict(zip(columns, row)) for row in cursor.fetchall()]
            return results
        except psycopg2.OperationalError as e:
            # Connection went stale - close it and retry with fresh pool
            if retry and is_retriable_error(str(e)):
                logger.warning(f"Database connection error, retrying with fresh pool: {e}")
                try:
                    if conn:
                        conn.close()
                except Exception:
                    pass
                # Recreate the pool
                self._pool = get_connection_pool(force_new=True)
                return self.execute_query(query, params, retry=False)
            raise
        finally:
            if cursor:
                try:
                    cursor.close()
                except Exception:
                    pass
            if conn:
                try:
                    self.return_connection(conn)
                except Exception:
                    pass  # Connection may already be closed

    def get_current_gameweek(self):
        """Get the current gameweek based on game_weeks deadline"""
        cache_key = 'current_gameweek'
        cached = get_query_cache(cache_key)
        if cached is not None:
            return cached

        query = f"""
            SELECT gameweek
            FROM game_weeks
            WHERE season = '{self.CURRENT_SEASON}'
              AND deadline < NOW()
            ORDER BY deadline DESC
            LIMIT 1
        """
        result = self.execute_query(query)
        gw = result[0]['gameweek'] if result else 1
        set_query_cache(cache_key, gw)
        return gw

    def get_next_deadline(self):
        """Get the deadline for the next gameweek"""
        cache_key = 'next_deadline'
        cached = get_query_cache(cache_key)
        if cached is not None:
            return cached

        query = f"""
            SELECT gameweek, deadline
            FROM game_weeks
            WHERE season = '{self.CURRENT_SEASON}'
              AND deadline > NOW()
            ORDER BY deadline ASC
            LIMIT 1
        """
        result = self.execute_query(query)
        deadline = result[0] if result else None
        set_query_cache(cache_key, deadline)
        return deadline

    def get_top_gw_performers(self, gameweek, limit=10):
        """Get top performers for a specific gameweek"""
        query = f"""
            SELECT
                pgs.player_name,
                pgs.player_team_name as team,
                p.position,
                pgs.total_points as gw_points,
                pgs.goals_scored,
                pgs.assists,
                pgs.bonus
            FROM player_gameweek_stats pgs
            LEFT JOIN players p ON p.web_name = pgs.player_name
                                OR (p.first_name || ' ' || p.second_name) = pgs.player_name
            WHERE pgs.season = '{self.CURRENT_SEASON}'
              AND pgs.gameweek = %s
              AND pgs.total_points > 0
            ORDER BY pgs.total_points DESC
            LIMIT %s
        """
        return self.execute_query(query, (gameweek, limit))

    def get_fixtures_by_gameweek(self, gameweek):
        """Get fixtures for a specific gameweek"""
        query = f"""
            SELECT
                th.short_name as home_team,
                ta.short_name as away_team,
                f.team_h_difficulty as home_difficulty,
                f.team_a_difficulty as away_difficulty,
                f.kickoff_time
            FROM fixtures f
            JOIN teams th ON f.team_h_code = th.code AND th.season = '{self.CURRENT_SEASON}'
            JOIN teams ta ON f.team_a_code = ta.code AND ta.season = '{self.CURRENT_SEASON}'
            WHERE f.season = '{self.CURRENT_SEASON}'
              AND f.gameweek = %s
            ORDER BY f.kickoff_time
        """
        return self.execute_query(query, (gameweek,))

    def get_league_leaders_data(self):
        """
        Fetch all league leaders data in a single optimized query.
        Returns dict with: current_gw, top_scorers, top_assisters, top_points, defense_stats, attack_stats
        """
        cache_key = 'league_leaders'
        cached = get_query_cache(cache_key)
        if cached is not None:
            return cached

        query = f"""
            WITH current_gw AS (
                SELECT gameweek FROM game_weeks
                WHERE season = '{self.CURRENT_SEASON}' AND deadline < NOW()
                ORDER BY deadline DESC LIMIT 1
            ),
            scorers AS (
                SELECT player_name, SUM(goals_scored) as total_goals,
                       COUNT(DISTINCT gameweek) FILTER (WHERE minutes > 0) as games_played
                FROM player_gameweek_stats WHERE season = '{self.CURRENT_SEASON}'
                GROUP BY player_name HAVING SUM(goals_scored) > 0
                ORDER BY total_goals DESC LIMIT 10
            ),
            assisters AS (
                SELECT player_name, SUM(assists) as total_assists,
                       COUNT(DISTINCT gameweek) FILTER (WHERE minutes > 0) as games_played
                FROM player_gameweek_stats WHERE season = '{self.CURRENT_SEASON}'
                GROUP BY player_name HAVING SUM(assists) > 0
                ORDER BY total_assists DESC LIMIT 10
            ),
            points AS (
                SELECT player_name, player_team_name as team, SUM(total_points) as total_points,
                       COUNT(DISTINCT gameweek) FILTER (WHERE minutes > 0) as games
                FROM player_gameweek_stats WHERE season = '{self.CURRENT_SEASON}'
                GROUP BY player_name, player_team_name
                ORDER BY total_points DESC LIMIT 50
            ),
            defense AS (
                SELECT player_team_name as team,
                       COUNT(DISTINCT gameweek) FILTER (WHERE clean_sheets > 0) as clean_sheets,
                       COUNT(DISTINCT gameweek) as games
                FROM player_gameweek_stats
                WHERE season = '{self.CURRENT_SEASON}' AND player_team_name IS NOT NULL
                GROUP BY player_team_name ORDER BY clean_sheets DESC LIMIT 20
            ),
            attack AS (
                SELECT player_team_name as team, SUM(goals_scored) as goals_scored,
                       COUNT(DISTINCT gameweek) as games
                FROM player_gameweek_stats
                WHERE season = '{self.CURRENT_SEASON}' AND player_team_name IS NOT NULL
                GROUP BY player_team_name ORDER BY goals_scored DESC LIMIT 20
            )
            SELECT
                'gw' as data_type, (SELECT gameweek FROM current_gw)::text as col1,
                NULL as col2, NULL::bigint as col3, NULL::bigint as col4
            UNION ALL
            SELECT 'scorer', player_name, NULL, total_goals, games_played FROM scorers
            UNION ALL
            SELECT 'assister', player_name, NULL, total_assists, games_played FROM assisters
            UNION ALL
            SELECT 'points', player_name, team, total_points, games FROM points
            UNION ALL
            SELECT 'defense', team, NULL, clean_sheets, games FROM defense
            UNION ALL
            SELECT 'attack', team, NULL, goals_scored, games FROM attack;
        """
        results = self.execute_query(query)

        # Parse the combined results
        data = {
            'current_gw': 1,
            'top_scorers': [],
            'top_assisters': [],
            'top_points': [],
            'defense_stats': [],
            'attack_stats': []
        }

        for row in results:
            dtype = row['data_type']
            if dtype == 'gw':
                data['current_gw'] = int(row['col1']) if row['col1'] else 1
            elif dtype == 'scorer':
                data['top_scorers'].append({
                    'player_name': row['col1'],
                    'total_goals': row['col3'],
                    'games_played': row['col4']
                })
            elif dtype == 'assister':
                data['top_assisters'].append({
                    'player_name': row['col1'],
                    'total_assists': row['col3'],
                    'games_played': row['col4']
                })
            elif dtype == 'points':
                data['top_points'].append({
                    'player_name': row['col1'],
                    'team': row['col2'],
                    'total_points': row['col3'],
                    'games': row['col4']
                })
            elif dtype == 'defense':
                data['defense_stats'].append({
                    'team': row['col1'],
                    'clean_sheets': row['col3'],
                    'games': row['col4']
                })
            elif dtype == 'attack':
                data['attack_stats'].append({
                    'team': row['col1'],
                    'goals_scored': row['col3'],
                    'games': row['col4']
                })

        set_query_cache(cache_key, data)
        return data

    def get_league_table(self):
        """Compute Premier League table from player_gameweek_stats fixture results."""
        cache_key = 'pl_league_table'
        cached = get_query_cache(cache_key)
        if cached is not None:
            return cached

        query = f"""
            WITH fixture_team_results AS (
                SELECT DISTINCT ON (fixture_id, player_team_name)
                    fixture_id,
                    player_team_name AS team,
                    CASE WHEN was_home THEN team_h_score ELSE team_a_score END AS gf,
                    CASE WHEN was_home THEN team_a_score ELSE team_h_score END AS ga
                FROM player_gameweek_stats
                WHERE season = '{self.CURRENT_SEASON}'
                  AND team_h_score IS NOT NULL
                  AND team_a_score IS NOT NULL
                  AND player_team_name IS NOT NULL
                ORDER BY fixture_id, player_team_name
            )
            SELECT
                team,
                COUNT(*) AS played,
                SUM(CASE WHEN gf > ga THEN 1 ELSE 0 END) AS won,
                SUM(CASE WHEN gf = ga THEN 1 ELSE 0 END) AS drawn,
                SUM(CASE WHEN gf < ga THEN 1 ELSE 0 END) AS lost,
                SUM(gf) AS goals_for,
                SUM(ga) AS goals_against,
                SUM(gf) - SUM(ga) AS goal_diff,
                SUM(CASE WHEN gf > ga THEN 3 WHEN gf = ga THEN 1 ELSE 0 END) AS points
            FROM fixture_team_results
            GROUP BY team
            ORDER BY points DESC, goal_diff DESC, goals_for DESC;
        """
        results = self.execute_query(query)
        table = [dict(r) for r in results]
        set_query_cache(cache_key, table)
        return table

    _FPL_HEADERS = {
        'User-Agent': (
            'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) '
            'AppleWebKit/537.36 (KHTML, like Gecko) '
            'Chrome/120.0.0.0 Safari/537.36'
        )
    }

    def get_live_league_table(self):
        """Compute PL table from FPL API — includes in-progress match scores."""
        cache_key = 'fpl_fixtures:live_table'
        cached_result = get_query_cache(cache_key)
        if cached_result is not None:
            return cached_result

        # Bootstrap: team name lookup + current GW
        bootstrap_key = 'fpl_bootstrap:data'
        bootstrap = get_query_cache(bootstrap_key)
        if bootstrap is None:
            resp = requests.get(
                'https://fantasy.premierleague.com/api/bootstrap-static/',
                headers=self._FPL_HEADERS, timeout=15
            )
            resp.raise_for_status()
            bootstrap = resp.json()
            set_query_cache(bootstrap_key, bootstrap)

        team_lookup = {t['id']: t['short_name'] for t in bootstrap['teams']}

        # All season fixtures (scores populated for started ones)
        resp = requests.get(
            'https://fantasy.premierleague.com/api/fixtures/',
            headers=self._FPL_HEADERS, timeout=15
        )
        resp.raise_for_status()
        fixtures = resp.json()

        table = {}
        any_in_progress = False

        for fix in fixtures:
            if not fix.get('started') or fix.get('team_h_score') is None:
                continue
            if fix.get('started') and not fix.get('finished_provisional'):
                any_in_progress = True

            h_id, a_id = fix['team_h'], fix['team_a']
            hg, ag = fix['team_h_score'], fix['team_a_score']

            for team_id, gf, ga in [(h_id, hg, ag), (a_id, ag, hg)]:
                name = team_lookup.get(team_id, f'T{team_id}')
                if name not in table:
                    table[name] = {'team': name, 'played': 0, 'won': 0, 'drawn': 0,
                                   'lost': 0, 'goals_for': 0, 'goals_against': 0, 'points': 0}
                t = table[name]
                t['played'] += 1
                t['goals_for'] += gf
                t['goals_against'] += ga
                if gf > ga:
                    t['won'] += 1
                    t['points'] += 3
                elif gf == ga:
                    t['drawn'] += 1
                    t['points'] += 1
                else:
                    t['lost'] += 1

        sorted_table = sorted(
            table.values(),
            key=lambda x: (-x['points'], -(x['goals_for'] - x['goals_against']), -x['goals_for'])
        )
        for row in sorted_table:
            row['goal_diff'] = row['goals_for'] - row['goals_against']

        result = {
            'table': sorted_table,
            'any_in_progress': any_in_progress,
            'generated_at': datetime.utcnow().isoformat() + 'Z',
        }
        set_query_cache(cache_key, result)
        return result

    def get_total_players(self):
        """Get total FPL managers for ownership calculations"""
        query = f"""
            SELECT total_players
            FROM game_weeks
            WHERE season = '{self.CURRENT_SEASON}'
              AND total_players IS NOT NULL
            ORDER BY gameweek DESC
            LIMIT 1
        """
        result = self.execute_query(query)
        # Fallback to 10M if not found
        return result[0]['total_players'] if result and result[0]['total_players'] else 10000000

    def get_top_scorers(self, limit=10):
        """Get top scorers this season"""
        query = f"""
            SELECT
                player_name,
                SUM(goals_scored) as total_goals,
                COUNT(DISTINCT gameweek) FILTER (WHERE minutes > 0) as games_played,
                ROUND(SUM(goals_scored)::numeric / NULLIF(COUNT(DISTINCT gameweek) FILTER (WHERE minutes > 0), 0), 2) as goals_per_game
            FROM player_gameweek_stats
            WHERE season = '{self.CURRENT_SEASON}'
            GROUP BY player_name
            HAVING SUM(goals_scored) > 0
            ORDER BY total_goals DESC
            LIMIT {limit};
        """
        return self.execute_query(query)

    def get_top_assisters(self, limit=10):
        """Get top assist providers"""
        query = f"""
            SELECT
                player_name,
                SUM(assists) as total_assists,
                COUNT(DISTINCT gameweek) FILTER (WHERE minutes > 0) as games_played,
                ROUND(SUM(assists)::numeric / NULLIF(COUNT(DISTINCT gameweek) FILTER (WHERE minutes > 0), 0), 2) as assists_per_game
            FROM player_gameweek_stats
            WHERE season = '{self.CURRENT_SEASON}'
            GROUP BY player_name
            HAVING SUM(assists) > 0
            ORDER BY total_assists DESC
            LIMIT {limit};
        """
        return self.execute_query(query)

    def get_top_points(self, limit=10, position=None):
        """Get highest points scorers, optionally filtered by position"""
        position_filter = ""
        if position and position.upper() in ('GK', 'DEF', 'MID', 'FWD'):
            position_filter = f"AND p.position = '{position.upper()}'"

        query = f"""
            SELECT
                pgs.player_name,
                COALESCE(t.short_name, pgs.player_team_name) as team,
                p.position,
                SUM(pgs.total_points) as total_points,
                SUM(pgs.minutes) as minutes,
                COUNT(DISTINCT pgs.gameweek) FILTER (WHERE pgs.minutes > 0) as games
            FROM player_gameweek_stats pgs
            LEFT JOIN players p ON (p.first_name || ' ' || p.second_name) = pgs.player_name
                                OR p.web_name = pgs.player_name
            LEFT JOIN teams t ON p.team_code = t.code AND t.season = '{self.CURRENT_SEASON}'
            WHERE pgs.season = '{self.CURRENT_SEASON}'
            {position_filter}
            GROUP BY pgs.player_name, t.short_name, pgs.player_team_name, p.position
            ORDER BY total_points DESC
            LIMIT {limit};
        """
        return self.execute_query(query)

    def get_team_clean_sheets(self, limit=10):
        """Get teams with most clean sheets (count distinct GWs where team kept a CS)"""
        query = f"""
            SELECT
                player_team_name as team,
                COUNT(DISTINCT gameweek) FILTER (WHERE clean_sheets > 0) as clean_sheets,
                COUNT(DISTINCT gameweek) as games
            FROM player_gameweek_stats
            WHERE season = '{self.CURRENT_SEASON}'
              AND player_team_name IS NOT NULL
            GROUP BY player_team_name
            ORDER BY clean_sheets DESC
            LIMIT {limit};
        """
        return self.execute_query(query)

    def get_team_attack_stats(self, limit=10):
        """Get teams with most goals scored"""
        query = f"""
            SELECT
                player_team_name as team,
                SUM(goals_scored) as goals_scored,
                SUM(assists) as assists,
                COUNT(DISTINCT gameweek) as games,
                ROUND(SUM(goals_scored)::numeric / NULLIF(COUNT(DISTINCT gameweek), 0), 2) as goals_per_game
            FROM player_gameweek_stats
            WHERE season = '{self.CURRENT_SEASON}'
              AND player_team_name IS NOT NULL
            GROUP BY player_team_name
            ORDER BY goals_scored DESC
            LIMIT {limit};
        """
        return self.execute_query(query)

    def get_full_defense_stats(self, limit=20):
        """Get full defensive stats for all teams (count distinct GWs where team kept a CS)"""
        query = f"""
            SELECT
                player_team_name as team,
                COUNT(DISTINCT gameweek) FILTER (WHERE clean_sheets > 0) as clean_sheets,
                COUNT(DISTINCT gameweek) as games,
                ROUND(COUNT(DISTINCT gameweek) FILTER (WHERE clean_sheets > 0)::numeric / NULLIF(COUNT(DISTINCT gameweek), 0) * 100, 1) as cs_percentage
            FROM player_gameweek_stats
            WHERE season = '{self.CURRENT_SEASON}'
              AND player_team_name IS NOT NULL
            GROUP BY player_team_name
            ORDER BY clean_sheets DESC
            LIMIT {limit};
        """
        return self.execute_query(query)

    # Position-aware weights for gem score components (all sum to 1.0)
    _GEM_WEIGHTS = {
        'GK':  {'form': 0.20, 'xgi': 0.05, 'ict': 0.10, 'fdr': 0.25, 'value': 0.20, 'mins': 0.20},
        'DEF': {'form': 0.20, 'xgi': 0.10, 'ict': 0.15, 'fdr': 0.25, 'value': 0.15, 'mins': 0.15},
        'MID': {'form': 0.25, 'xgi': 0.25, 'ict': 0.15, 'fdr': 0.15, 'value': 0.10, 'mins': 0.10},
        'FWD': {'form': 0.25, 'xgi': 0.30, 'ict': 0.15, 'fdr': 0.15, 'value': 0.05, 'mins': 0.10},
    }
    _GEM_WEIGHTS_DEFAULT = {'form': 0.25, 'xgi': 0.20, 'ict': 0.15, 'fdr': 0.15, 'value': 0.15, 'mins': 0.10}

    @staticmethod
    def _percentile_rank(values, value):
        """Return 0-100 percentile rank of value within a list of values."""
        if not values or len(values) <= 1:
            return 50.0
        below = sum(1 for v in values if v < value)
        return round(below / (len(values) - 1) * 100, 1)

    def _query_hidden_gem_candidates(self, max_ownership, position=None):
        """Fetch raw hidden gem candidates with all metrics needed for scoring."""
        position_filter = ""
        if position and position.upper() in ('GK', 'DEF', 'MID', 'FWD'):
            position_filter = f"AND p.position = '{position.upper()}'"

        query = f"""
            WITH total_mgrs AS (
                SELECT COALESCE(total_players, 10000000) as total
                FROM game_weeks
                WHERE season = '{self.CURRENT_SEASON}' AND total_players IS NOT NULL
                ORDER BY gameweek DESC LIMIT 1
            ),
            latest_ownership AS (
                SELECT DISTINCT ON (player_name)
                    player_name,
                    player_team_name as team,
                    ROUND(selected::numeric / (SELECT total FROM total_mgrs) * 100, 1) as ownership_pct,
                    ROUND(value / 10.0, 1) as price,
                    gameweek
                FROM player_gameweek_stats
                WHERE season = '{self.CURRENT_SEASON}'
                  AND selected > 0
                  AND player_team_name IS NOT NULL
                ORDER BY player_name, gameweek DESC
            ),
            player_stats AS (
                SELECT
                    player_name,
                    SUM(total_points) as total_points,
                    SUM(goals_scored) as goals,
                    SUM(assists) as assists,
                    ROUND(AVG(expected_goals), 3) as avg_xg,
                    ROUND(AVG(expected_assists), 3) as avg_xa,
                    ROUND(AVG(expected_goal_involvements), 3) as avg_xgi,
                    ROUND(AVG(expected_goals_conceded), 3) as avg_xgc,
                    ROUND(AVG(ict_index), 2) as avg_ict,
                    SUM(bonus) as total_bonus,
                    COUNT(DISTINCT gameweek) as games_in_window,
                    COUNT(DISTINCT gameweek) FILTER (WHERE minutes >= 60) as starts,
                    SUM(clean_sheets) as clean_sheets
                FROM player_gameweek_stats
                WHERE season = '{self.CURRENT_SEASON}'
                  AND gameweek >= (SELECT MAX(gameweek) - 4 FROM player_gameweek_stats WHERE season = '{self.CURRENT_SEASON}')
                GROUP BY player_name
            )
            SELECT
                ps.player_name,
                COALESCE(t.short_name, lo.team) as team,
                p.position,
                lo.price as current_price,
                ROUND(lo.ownership_pct, 2) as ownership,
                ps.total_points as points_last_5,
                ps.goals,
                ps.assists,
                ps.avg_xg,
                ps.avg_xa,
                ps.avg_xgi,
                ps.avg_xgc,
                ps.avg_ict,
                ps.total_bonus,
                ps.games_in_window,
                ps.starts,
                ps.clean_sheets
            FROM player_stats ps
            JOIN latest_ownership lo ON ps.player_name = lo.player_name
            LEFT JOIN players p ON p.web_name = ps.player_name
                                OR (p.first_name || ' ' || p.second_name) = ps.player_name
            LEFT JOIN teams t ON p.team_code = t.code AND t.season = '{self.CURRENT_SEASON}'
            WHERE lo.ownership_pct < {max_ownership}
              AND ps.total_points > 10
              {position_filter}
            ORDER BY ps.total_points DESC
            LIMIT 50;
        """
        return self.execute_query(query)

    def get_hidden_gems(self, max_ownership=5.0, limit=15, position=None):
        """Find low-owned players with composite gem score based on form, xGI, ICT, fixtures, value, and minutes."""
        raw_gems = self._query_hidden_gem_candidates(max_ownership, position)
        if not raw_gems:
            return []

        # Build avg FDR per team from fixture difficulty matrix
        fdr_matrix = self.get_fixture_difficulty_matrix(3)
        team_avg_fdr = {}
        for team_data in fdr_matrix.get('teams', []):
            fixtures = team_data.get('fixtures', [])
            if fixtures:
                team_avg_fdr[team_data['short_name']] = sum(f['difficulty'] for f in fixtures[:3]) / len(fixtures[:3])
            else:
                team_avg_fdr[team_data['short_name']] = 3.0

        # Compute raw component values
        for gem in raw_gems:
            pos = gem.get('position') or 'MID'
            team = gem.get('team', '')
            price = max(float(gem.get('current_price', 4.0)), 0.1)

            gem['form_raw'] = float(gem.get('points_last_5', 0))

            # xGI: for GKs use inverted xGC, for others use avg_xgi
            if pos == 'GK':
                xgc = float(gem.get('avg_xgc') or 1.0)
                gem['xgi_raw'] = max(0, 1.0 - xgc)
            else:
                gem['xgi_raw'] = float(gem.get('avg_xgi') or 0)

            gem['ict_raw'] = float(gem.get('avg_ict') or 0)
            gem['value_raw'] = gem['form_raw'] / price

            # Minutes consistency: starts / games available
            games = max(int(gem.get('games_in_window', 1) or 1), 1)
            starts = int(gem.get('starts', 0) or 0)
            gem['mins_score'] = round((starts / games) * 100, 1)

            # Fixture score: invert FDR (lower difficulty = higher score)
            avg_fdr = team_avg_fdr.get(team, 3.0)
            gem['fdr_score'] = round(max(0, min(100, (6.0 - avg_fdr) / 4.0 * 100)), 1)
            gem['avg_fdr'] = round(avg_fdr, 2)

        # Group by position for percentile ranking
        by_position = {}
        for gem in raw_gems:
            pos = gem.get('position') or 'MID'
            by_position.setdefault(pos, []).append(gem)

        for pos, group in by_position.items():
            for metric in ('form_raw', 'xgi_raw', 'ict_raw', 'value_raw'):
                values = [g[metric] for g in group]
                score_key = metric.replace('_raw', '_score')
                for g in group:
                    g[score_key] = self._percentile_rank(values, g[metric])

        # Compute composite gem_score with position-aware weights
        for gem in raw_gems:
            pos = gem.get('position') or 'MID'
            w = self._GEM_WEIGHTS.get(pos, self._GEM_WEIGHTS_DEFAULT)
            gem['gem_score'] = round(
                w['form']  * gem['form_score']  +
                w['xgi']   * gem['xgi_score']   +
                w['ict']   * gem['ict_score']    +
                w['fdr']   * gem['fdr_score']    +
                w['value'] * gem['value_score']  +
                w['mins']  * gem['mins_score'],
                1
            )

        raw_gems.sort(key=lambda g: g['gem_score'], reverse=True)
        return raw_gems[:limit]

    def get_top_by_position(self, position: str, limit: int = 5):
        """
        Get top players by position from database
        Position: 'GKP', 'DEF', 'MID', 'FWD'
        """
        query = f"""
            WITH total_mgrs AS (
                SELECT COALESCE(total_players, 10000000) as total
                FROM game_weeks
                WHERE season = '{self.CURRENT_SEASON}' AND total_players IS NOT NULL
                ORDER BY gameweek DESC LIMIT 1
            ),
            player_stats AS (
                SELECT
                    pgs.player_name,
                    pgs.player_team_name as team,
                    SUM(pgs.total_points) as total_points,
                    COUNT(DISTINCT pgs.gameweek) FILTER (WHERE pgs.minutes > 0) as games,
                    ROUND(SUM(pgs.total_points)::numeric / NULLIF(COUNT(DISTINCT pgs.gameweek) FILTER (WHERE pgs.minutes > 0), 0), 2) as ppg,
                    ROUND(MAX(pgs.value) / 10.0, 1) as price,
                    ROUND(MAX(pgs.selected)::numeric / (SELECT total FROM total_mgrs) * 100, 1) as ownership
                FROM player_gameweek_stats pgs
                WHERE pgs.season = '{self.CURRENT_SEASON}'
                GROUP BY pgs.player_name, pgs.player_team_name
            )
            SELECT
                ps.player_name,
                ps.team,
                ps.total_points,
                ps.games,
                ps.ppg,
                ps.price,
                ps.ownership,
                p.position
            FROM player_stats ps
            LEFT JOIN players p ON p.web_name = ps.player_name
                                OR (p.first_name || ' ' || p.second_name) = ps.player_name
            WHERE p.position = %s
            ORDER BY ps.total_points DESC
            LIMIT {limit};
        """
        return self.execute_query(query, (position,))

    def get_budget_picks(self, position: str, max_price: float = 6.0, limit: int = 5):
        """
        Get best value players by position (points per million)
        """
        query = f"""
            WITH total_mgrs AS (
                SELECT COALESCE(total_players, 10000000) as total
                FROM game_weeks
                WHERE season = '{self.CURRENT_SEASON}' AND total_players IS NOT NULL
                ORDER BY gameweek DESC LIMIT 1
            ),
            player_stats AS (
                SELECT
                    pgs.player_name,
                    pgs.player_team_name as team,
                    SUM(pgs.total_points) as total_points,
                    COUNT(DISTINCT pgs.gameweek) FILTER (WHERE pgs.minutes > 0) as games,
                    ROUND(MAX(pgs.value) / 10.0, 1) as price,
                    ROUND(MAX(pgs.selected)::numeric / (SELECT total FROM total_mgrs) * 100, 1) as ownership
                FROM player_gameweek_stats pgs
                WHERE pgs.season = '{self.CURRENT_SEASON}'
                GROUP BY pgs.player_name, pgs.player_team_name
                HAVING SUM(pgs.total_points) > 20
            )
            SELECT
                ps.player_name,
                ps.team,
                ps.total_points,
                ps.games,
                ps.price,
                ps.ownership,
                p.position,
                ROUND(ps.total_points / NULLIF(ps.price, 0), 2) as value_score
            FROM player_stats ps
            LEFT JOIN players p ON p.web_name = ps.player_name
                                OR (p.first_name || ' ' || p.second_name) = ps.player_name
            WHERE p.position = %s
              AND ps.price <= {max_price}
            ORDER BY value_score DESC
            LIMIT {limit};
        """
        return self.execute_query(query, (position,))

    def get_in_form_players(self, min_points_last_5: int = 20, limit: int = 10):
        """
        Get players with best recent form (last 5 gameweeks)
        """
        current_gw = self.get_current_gameweek()
        start_gw = max(1, current_gw - 4)

        query = f"""
            WITH total_mgrs AS (
                SELECT COALESCE(total_players, 10000000) as total
                FROM game_weeks
                WHERE season = '{self.CURRENT_SEASON}' AND total_players IS NOT NULL
                ORDER BY gameweek DESC LIMIT 1
            ),
            recent_form AS (
                SELECT
                    pgs.player_name,
                    pgs.player_team_name as team,
                    SUM(pgs.total_points) as points_last_5,
                    COUNT(DISTINCT pgs.gameweek) FILTER (WHERE pgs.minutes > 0) as games_played,
                    ROUND(AVG(pgs.total_points), 2) as avg_points,
                    ROUND(MAX(pgs.value) / 10.0, 1) as price,
                    ROUND(MAX(pgs.selected)::numeric / (SELECT total FROM total_mgrs) * 100, 1) as ownership
                FROM player_gameweek_stats pgs
                WHERE pgs.season = '{self.CURRENT_SEASON}'
                  AND pgs.gameweek >= {start_gw}
                GROUP BY pgs.player_name, pgs.player_team_name
                HAVING SUM(pgs.total_points) >= {min_points_last_5}
            )
            SELECT
                rf.player_name,
                rf.team,
                rf.points_last_5,
                rf.games_played,
                rf.avg_points,
                rf.price,
                rf.ownership,
                p.position
            FROM recent_form rf
            LEFT JOIN players p ON p.web_name = rf.player_name
                                OR (p.first_name || ' ' || p.second_name) = rf.player_name
            ORDER BY rf.points_last_5 DESC
            LIMIT {limit};
        """
        return self.execute_query(query)

    def get_player_form(self, player_name, last_n_games=10):
        """Get player's recent form (resolves exact player first to avoid name collisions)"""
        # First resolve the exact player_name from player_gameweek_stats
        resolve_query = f"""
            SELECT player_name FROM (
                SELECT DISTINCT pgs.player_name,
                    CASE
                        WHEN p.web_name ILIKE %s THEN 1
                        WHEN pgs.player_name ILIKE %s THEN 2
                        ELSE 3
                    END as priority
                FROM player_gameweek_stats pgs
                LEFT JOIN players p ON (p.first_name || ' ' || p.second_name) = pgs.player_name
                                    OR p.web_name = pgs.player_name
                WHERE (p.web_name ILIKE %s OR pgs.player_name ILIKE %s)
                  AND pgs.season = '{self.CURRENT_SEASON}'
            ) sub
            ORDER BY priority, LENGTH(player_name)
            LIMIT 1;
        """
        resolved = self.execute_query(resolve_query, (player_name, player_name, player_name, player_name))
        if not resolved:
            return []
        exact_name = resolved[0]['player_name']

        query = f"""
            SELECT
                gameweek,
                opponent_team_name as opponent,
                CASE WHEN was_home THEN 'H' ELSE 'A' END as venue,
                total_points as points,
                goals_scored as goals,
                assists,
                minutes,
                bonus,
                ROUND(expected_goals, 2) as xg,
                ROUND(expected_assists, 2) as xa
            FROM player_gameweek_stats
            WHERE player_name = %s
              AND season = '{self.CURRENT_SEASON}'
              AND minutes > 0
            ORDER BY gameweek DESC
            LIMIT {last_n_games};
        """
        return self.execute_query(query, (exact_name,))

    def get_team_fixtures(self, team_name, next_n=5):
        """Get team's upcoming fixtures"""
        query = f"""
            WITH team_info AS (
                SELECT id, short_name
                FROM teams
                WHERE name ILIKE %s
                  AND season = '{self.CURRENT_SEASON}'
                LIMIT 1
            ),
            next_gameweeks AS (
                SELECT gameweek
                FROM game_weeks
                WHERE season = '{self.CURRENT_SEASON}'
                  AND deadline > NOW()
                ORDER BY deadline ASC
                LIMIT {next_n}
            ),
            team_fixtures AS (
                SELECT
                    f.gameweek,
                    f.team_h_code,
                    f.team_a_code,
                    f.team_h_difficulty,
                    f.team_a_difficulty,
                    ti.id as team_id
                FROM fixtures f
                CROSS JOIN team_info ti
                WHERE f.season = '{self.CURRENT_SEASON}'
                  AND f.gameweek IN (SELECT gameweek FROM next_gameweeks)
                  AND (f.team_h_code = ti.id OR f.team_a_code = ti.id)
            )
            SELECT
                tf.gameweek,
                CASE
                    WHEN tf.team_h_code = tf.team_id THEN 'H'
                    ELSE 'A'
                END as venue,
                CASE
                    WHEN tf.team_h_code = tf.team_id THEN
                        (SELECT short_name FROM teams WHERE id = tf.team_a_code AND season = '{self.CURRENT_SEASON}')
                    ELSE
                        (SELECT short_name FROM teams WHERE id = tf.team_h_code AND season = '{self.CURRENT_SEASON}')
                END as opponent,
                CASE
                    WHEN tf.team_h_code = tf.team_id THEN tf.team_h_difficulty
                    ELSE tf.team_a_difficulty
                END as difficulty
            FROM team_fixtures tf
            ORDER BY tf.gameweek;
        """
        return self.execute_query(query, (f'%{team_name}%',))

    def get_fixture_difficulty_matrix(self, next_n=5):
        """Get fixture difficulty for all teams for next N gameweeks"""
        current_gw = self.get_current_gameweek()

        query = f"""
            WITH next_gameweeks AS (
                SELECT gameweek
                FROM game_weeks
                WHERE season = '{self.CURRENT_SEASON}'
                  AND deadline > NOW()
                ORDER BY deadline ASC
                LIMIT {next_n}
            ),
            all_teams AS (
                SELECT id, short_name, name
                FROM teams
                WHERE season = '{self.CURRENT_SEASON}'
                ORDER BY name
            ),
            team_fixtures AS (
                SELECT
                    t.short_name as team,
                    t.name as team_name,
                    f.gameweek,
                    CASE
                        WHEN f.team_h_code = t.id THEN 'H'
                        ELSE 'A'
                    END as venue,
                    CASE
                        WHEN f.team_h_code = t.id THEN
                            (SELECT short_name FROM teams WHERE id = f.team_a_code AND season = '{self.CURRENT_SEASON}')
                        ELSE
                            (SELECT short_name FROM teams WHERE id = f.team_h_code AND season = '{self.CURRENT_SEASON}')
                    END as opponent,
                    CASE
                        WHEN f.team_h_code = t.id THEN f.team_h_difficulty
                        ELSE f.team_a_difficulty
                    END as difficulty
                FROM all_teams t
                JOIN fixtures f ON (f.team_h_code = t.id OR f.team_a_code = t.id)
                WHERE f.season = '{self.CURRENT_SEASON}'
                  AND f.gameweek IN (SELECT gameweek FROM next_gameweeks)
            )
            SELECT team, team_name, gameweek, venue, opponent, difficulty
            FROM team_fixtures
            ORDER BY team_name, gameweek;
        """

        results = self.execute_query(query)

        # Transform into matrix format, grouping fixtures by gameweek
        # so DGW teams get multiple opponents in one slot instead of extra columns
        matrix = {}
        gameweeks = set()

        for row in results:
            team = row['team']
            if team not in matrix:
                matrix[team] = {
                    'name': row['team_name'],
                    'short_name': team,
                    'fixtures': [],
                    '_by_gw': {}  # temp: group fixtures by gameweek
                }
            gw = row['gameweek']
            fixture = {
                'gameweek': gw,
                'venue': row['venue'],
                'opponent': row['opponent'],
                'difficulty': row['difficulty']
            }
            matrix[team]['_by_gw'].setdefault(gw, []).append(fixture)
            gameweeks.add(gw)

        sorted_gws = sorted(gameweeks)

        # Build fixtures list: one entry per gameweek slot (DGW = multiple opponents)
        for team_data in matrix.values():
            by_gw = team_data.pop('_by_gw')
            for gw in sorted_gws:
                fixtures_in_gw = by_gw.get(gw, [])
                if len(fixtures_in_gw) == 1:
                    fixtures_in_gw[0]['fixture_count'] = 1
                    team_data['fixtures'].append(fixtures_in_gw[0])
                elif len(fixtures_in_gw) > 1:
                    # DGW: combine into one slot with multiple opponents
                    opponents = ', '.join(f"{f['opponent']} ({f['venue']})" for f in fixtures_in_gw)
                    avg_diff = round(sum(f['difficulty'] for f in fixtures_in_gw) / len(fixtures_in_gw))
                    team_data['fixtures'].append({
                        'gameweek': gw,
                        'venue': 'DGW',
                        'opponent': opponents,
                        'difficulty': avg_diff,
                        'is_dgw': True,
                        'fixture_count': len(fixtures_in_gw)
                    })
                else:
                    # Blank gameweek (team doesn't play)
                    team_data['fixtures'].append({
                        'gameweek': gw,
                        'venue': '-',
                        'opponent': 'BGW',
                        'difficulty': 3,
                        'is_bgw': True
                    })

        return {
            'teams': list(matrix.values()),
            'gameweeks': sorted_gws
        }

    def get_upcoming_fixtures(self, gameweek=None):
        """Get fixtures for a specific gameweek or next upcoming"""
        if gameweek is None:
            gameweek = self.get_current_gameweek() + 1

        query = f"""
            SELECT
                f.gameweek,
                f.kickoff_time,
                th.short_name as home_team,
                th.name as home_team_name,
                ta.short_name as away_team,
                ta.name as away_team_name,
                f.team_h_score as home_score,
                f.team_a_score as away_score,
                f.team_h_difficulty as home_difficulty,
                f.team_a_difficulty as away_difficulty
            FROM fixtures f
            JOIN teams th ON f.team_h_code = th.id AND th.season = '{self.CURRENT_SEASON}'
            JOIN teams ta ON f.team_a_code = ta.id AND ta.season = '{self.CURRENT_SEASON}'
            WHERE f.season = '{self.CURRENT_SEASON}'
              AND f.gameweek = %s
            ORDER BY f.kickoff_time;
        """
        return self.execute_query(query, (gameweek,))

    def get_all_teams(self):
        """Get all teams for the current season"""
        query = f"""
            SELECT id, code, name, short_name
            FROM teams
            WHERE season = '{self.CURRENT_SEASON}'
            ORDER BY name;
        """
        return self.execute_query(query)

    def compare_players(self, player1, player2):
        """Compare two players' stats - finds best match for each search term"""
        query = f"""
            WITH total_mgrs AS (
                SELECT COALESCE(total_players, 10000000) as total
                FROM game_weeks
                WHERE season = '{self.CURRENT_SEASON}' AND total_players IS NOT NULL
                ORDER BY gameweek DESC LIMIT 1
            ),
            player_data AS (
                SELECT
                    pgs.player_name,
                    pgs.player_team_name as team,
                    SUM(pgs.total_points) as points,
                    SUM(pgs.goals_scored) as goals,
                    SUM(pgs.assists) as assists,
                    SUM(pgs.minutes) as minutes,
                    SUM(pgs.bonus) as bonus,
                    ROUND(AVG(pgs.expected_goals), 2) as avg_xg,
                    ROUND(AVG(pgs.expected_assists), 2) as avg_xa,
                    ROUND(AVG(pgs.expected_goals) + AVG(pgs.expected_assists), 2) as avg_xgi,
                    COUNT(DISTINCT pgs.gameweek) FILTER (WHERE pgs.minutes > 0) as games_played,
                    ROUND(SUM(pgs.total_points)::numeric / NULLIF(COUNT(DISTINCT pgs.gameweek) FILTER (WHERE pgs.minutes > 0), 0), 1) as points_per_game,
                    ROUND(MAX(pgs.value) / 10.0, 1) as current_price,
                    ROUND(MAX(pgs.selected)::numeric / (SELECT total FROM total_mgrs) * 100, 1) as ownership,
                    ROUND(SUM(pgs.influence), 1) as influence,
                    ROUND(SUM(pgs.creativity), 1) as creativity,
                    ROUND(SUM(pgs.threat), 1) as threat,
                    ROUND(SUM(pgs.ict_index), 1) as ict_index
                FROM player_gameweek_stats pgs
                WHERE pgs.season = '{self.CURRENT_SEASON}'
                  AND (pgs.player_name ILIKE %s OR pgs.player_name ILIKE %s)
                GROUP BY pgs.player_name, pgs.player_team_name
            ),
            -- Best match for player1: exact > starts with > contains, then by total points
            best_p1 AS (
                SELECT player_name FROM player_data
                WHERE player_name ILIKE %s
                ORDER BY
                    CASE
                        WHEN LOWER(player_name) = LOWER(%s) THEN 1
                        WHEN LOWER(player_name) LIKE LOWER(%s) || '%%' THEN 2
                        ELSE 3
                    END,
                    points DESC
                LIMIT 1
            ),
            -- Best match for player2: exact > starts with > contains, then by total points
            best_p2 AS (
                SELECT player_name FROM player_data
                WHERE player_name ILIKE %s
                  AND player_name NOT IN (SELECT player_name FROM best_p1)
                ORDER BY
                    CASE
                        WHEN LOWER(player_name) = LOWER(%s) THEN 1
                        WHEN LOWER(player_name) LIKE LOWER(%s) || '%%' THEN 2
                        ELSE 3
                    END,
                    points DESC
                LIMIT 1
            )
            SELECT
                pd.*,
                p.position
            FROM player_data pd
            LEFT JOIN players p ON p.web_name = pd.player_name
                                OR (p.first_name || ' ' || p.second_name) = pd.player_name
            WHERE pd.player_name IN (SELECT player_name FROM best_p1)
               OR pd.player_name IN (SELECT player_name FROM best_p2)
            ORDER BY
                CASE WHEN pd.player_name IN (SELECT player_name FROM best_p1) THEN 1 ELSE 2 END;
        """
        return self.execute_query(query, (
            f'%{player1}%', f'%{player2}%',  # player_data WHERE
            f'%{player1}%', player1, player1,  # best_p1
            f'%{player2}%', player2, player2   # best_p2
        ))

    def get_player_stats(self, player_name):
        """Get detailed stats for a single player (exact match prioritized over substring)"""
        query = f"""
            WITH total_mgrs AS (
                SELECT COALESCE(total_players, 10000000) as total
                FROM game_weeks
                WHERE season = '{self.CURRENT_SEASON}' AND total_players IS NOT NULL
                ORDER BY gameweek DESC LIMIT 1
            )
            SELECT
                pgs.player_name,
                COALESCE(t.short_name, pgs.player_team_name) as team,
                p.position,
                SUM(pgs.total_points) as points,
                SUM(pgs.goals_scored) as goals,
                SUM(pgs.assists) as assists,
                SUM(pgs.minutes) as minutes,
                SUM(pgs.bonus) as bonus,
                SUM(pgs.clean_sheets) as clean_sheets,
                ROUND(AVG(pgs.expected_goals), 2) as avg_xg,
                ROUND(AVG(pgs.expected_assists), 2) as avg_xa,
                ROUND(AVG(pgs.ict_index), 1) as avg_ict,
                ROUND(AVG(pgs.influence), 1) as avg_influence,
                ROUND(AVG(pgs.creativity), 1) as avg_creativity,
                ROUND(AVG(pgs.threat), 1) as avg_threat,
                COUNT(DISTINCT pgs.gameweek) FILTER (WHERE pgs.minutes > 0) as games_played,
                ROUND(SUM(pgs.total_points)::numeric / NULLIF(COUNT(DISTINCT pgs.gameweek) FILTER (WHERE pgs.minutes > 0), 0), 1) as points_per_game,
                ROUND(MAX(pgs.value) / 10.0, 1) as current_price,
                ROUND(MAX(pgs.selected)::numeric / (SELECT total FROM total_mgrs) * 100, 1) as ownership,
                CASE
                    WHEN p.web_name ILIKE %s THEN 1
                    WHEN pgs.player_name ILIKE %s THEN 2
                    WHEN pgs.player_name ILIKE %s THEN 3
                    ELSE 4
                END as match_priority
            FROM player_gameweek_stats pgs
            LEFT JOIN players p ON (p.first_name || ' ' || p.second_name) = pgs.player_name
                                OR p.web_name = pgs.player_name
            LEFT JOIN teams t ON p.team_code = t.code AND t.season = '{self.CURRENT_SEASON}'
            WHERE (p.web_name ILIKE %s
                   OR pgs.player_name ILIKE %s
                   OR pgs.player_name ILIKE %s)
              AND pgs.season = '{self.CURRENT_SEASON}'
            GROUP BY pgs.player_name, t.short_name, pgs.player_team_name, p.position, p.web_name
            ORDER BY match_priority, SUM(pgs.total_points) DESC
            LIMIT 1;
        """
        result = self.execute_query(query, (
            player_name, player_name, f'%{player_name}%',
            player_name, player_name, f'%{player_name}%'
        ))
        return result[0] if result else None

    def get_player_fixtures(self, player_name, next_n=5):
        """Get player's upcoming fixtures (exact match prioritized)"""
        query = f"""
            WITH player_team_info AS (
                SELECT t.id as team_id, t.name as team_name, t.short_name
                FROM players p
                JOIN teams t ON p.team_code = t.code AND t.season = '{self.CURRENT_SEASON}'
                WHERE p.web_name ILIKE %s
                   OR (p.first_name || ' ' || p.second_name) ILIKE %s
                ORDER BY
                    CASE
                        WHEN p.web_name ILIKE %s THEN 1
                        WHEN (p.first_name || ' ' || p.second_name) ILIKE %s THEN 2
                        ELSE 3
                    END
                LIMIT 1
            ),
            next_gameweeks AS (
                SELECT gameweek
                FROM game_weeks
                WHERE season = '{self.CURRENT_SEASON}'
                  AND deadline > NOW()
                ORDER BY deadline ASC
                LIMIT {next_n}
            ),
            player_fixtures AS (
                SELECT
                    f.gameweek,
                    f.team_h_code,
                    f.team_a_code,
                    f.team_h_difficulty,
                    f.team_a_difficulty,
                    pti.team_id as player_team_id
                FROM fixtures f
                CROSS JOIN player_team_info pti
                WHERE f.season = '{self.CURRENT_SEASON}'
                  AND f.gameweek IN (SELECT gameweek FROM next_gameweeks)
                  AND (f.team_h_code = pti.team_id OR f.team_a_code = pti.team_id)
            )
            SELECT
                pf.gameweek,
                CASE
                    WHEN pf.team_h_code = pf.player_team_id THEN 'H'
                    ELSE 'A'
                END as venue,
                CASE
                    WHEN pf.team_h_code = pf.player_team_id THEN
                        (SELECT short_name FROM teams WHERE id = pf.team_a_code AND season = '{self.CURRENT_SEASON}')
                    ELSE
                        (SELECT short_name FROM teams WHERE id = pf.team_h_code AND season = '{self.CURRENT_SEASON}')
                END as opponent,
                CASE
                    WHEN pf.team_h_code = pf.player_team_id THEN pf.team_h_difficulty
                    ELSE pf.team_a_difficulty
                END as difficulty
            FROM player_fixtures pf
            ORDER BY pf.gameweek;
        """
        return self.execute_query(query, (player_name, player_name, player_name, player_name))


# Singleton instance for convenience
_service = None

def get_fpl_service():
    """Get singleton FPL data service instance"""
    global _service
    if _service is None:
        _service = FPLDataService()
    return _service
