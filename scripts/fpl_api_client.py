"""
FPL API Client
Fetches data from the official Fantasy Premier League API
"""
import requests
import time
import logging
import hashlib
import base64
import secrets
import json
import re
from typing import Dict, List, Optional
from datetime import datetime, timedelta
from urllib.parse import urlparse, parse_qs

logger = logging.getLogger(__name__)

# Base URL for FPL API
FPL_BASE_URL = "https://fantasy.premierleague.com/api"

# Rate limiting - be respectful to the API
REQUEST_DELAY = 0.5  # seconds between requests

# Global cache for expensive API calls
_api_cache = {}
_cache_timestamps = {}

# Cache TTL in seconds
CACHE_TTL = {
    'bootstrap-static': 300,  # 5 minutes - rarely changes
    'team_info': 120,  # 2 minutes
    'team_picks': 60,  # 1 minute
    'default': 60
}


def get_cache_key(endpoint: str, *args) -> str:
    """Generate cache key from endpoint and args"""
    return f"{endpoint}:{':'.join(str(a) for a in args)}"


def get_cached(key: str):
    """Get value from cache if not expired"""
    if key in _api_cache and key in _cache_timestamps:
        # Determine TTL based on endpoint
        endpoint = key.split(':')[0]
        ttl = CACHE_TTL.get(endpoint, CACHE_TTL['default'])

        if datetime.now() - _cache_timestamps[key] < timedelta(seconds=ttl):
            return _api_cache[key]
    return None


def set_cached(key: str, value):
    """Set value in cache with timestamp"""
    _api_cache[key] = value
    _cache_timestamps[key] = datetime.now()


def clear_cache():
    """Clear all cached data"""
    _api_cache.clear()
    _cache_timestamps.clear()


def clear_team_cache(team_id: int):
    """Clear cache for a specific team (picks, info, etc.)"""
    global _api_cache, _cache_timestamps
    keys_to_remove = [
        key for key in _api_cache.keys()
        if str(team_id) in key or 'team_picks' in key or 'team_info' in key
    ]
    for key in keys_to_remove:
        _api_cache.pop(key, None)
        _cache_timestamps.pop(key, None)
    logger.info(f"Cleared {len(keys_to_remove)} cache entries for team {team_id}")


class FPLAPIClient:
    """Client for interacting with the FPL API"""

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) '
                          'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/144.0.0.0 Safari/537.36'
        })
        self.logged_in = False
        self.user_info = None
        self.jwt_token = None

    def get_user_info(self) -> Optional[Dict]:
        """
        Get logged-in user's info including team ID

        Returns:
            Dict with user info or None if not logged in
        """
        return self._make_request('me')

    def get_my_team(self, team_id: int = None) -> Optional[Dict]:
        """
        Get user's current team (picks, transfers available, etc.)

        Args:
            team_id: FPL team ID (will use logged-in user's ID if not provided)

        Returns:
            Dict with team picks and info
        """
        if team_id is None:
            if self.user_info and 'player' in self.user_info:
                team_id = self.user_info['player'].get('entry')
            else:
                logger.error("No team ID provided and not logged in")
                return None

        return self._make_request(f'my-team/{team_id}')

    def get_team_info(self, team_id: int) -> Optional[Dict]:
        """
        Get overall team info (points, rank, history)

        Args:
            team_id: FPL team ID

        Returns:
            Dict with team overview
        """
        # Check cache first
        cache_key = get_cache_key('team_info', team_id)
        cached = get_cached(cache_key)
        if cached:
            return cached

        data = self._make_request(f'entry/{team_id}')
        if data:
            set_cached(cache_key, data)
        return data

    def get_team_history(self, team_id: int) -> Optional[Dict]:
        """
        Get team's gameweek history

        Args:
            team_id: FPL team ID

        Returns:
            Dict with current season and past seasons history
        """
        return self._make_request(f'entry/{team_id}/history')

    def get_team_transfers(self, team_id: int) -> Optional[List[Dict]]:
        """
        Get team's transfer history

        Args:
            team_id: FPL team ID

        Returns:
            List of transfers made
        """
        return self._make_request(f'entry/{team_id}/transfers')

    def get_team_picks(self, team_id: int, gameweek: int, force_refresh: bool = False) -> Optional[Dict]:
        """
        Get team's picks for a specific gameweek (public endpoint, no auth needed)

        Args:
            team_id: FPL team ID
            gameweek: Gameweek number
            force_refresh: If True, bypass any caching

        Returns:
            Dict with picks, entry_history, etc.
        """
        return self._make_request(f'entry/{team_id}/event/{gameweek}/picks', bust_cache=force_refresh)

    def get_gw_live(self, gameweek: int) -> Dict[int, Dict]:
        """
        Get live points and stats for all players in a gameweek.
        Works for both current and past gameweeks.

        Returns:
            Dict keyed by element ID: {element_id: {total_points, minutes, goals_scored, ...}}
        """
        data = self._make_request(f'event/{gameweek}/live')
        if not data:
            return {}
        return {e['id']: e['stats'] for e in data.get('elements', [])}

    # FPL rules since 2024-25: unused free transfers roll over up to this cap.
    MAX_FREE_TRANSFERS = 5

    @staticmethod
    def _ft_result(free, made=0, status="Normal", cost=0, **extra) -> Dict:
        result = {
            "free_transfers": free,
            "remaining_transfers": max(0, free - made),
            "transfers_made_this_gw": made,
            "status": status,
            "banked": free > 1,
            "points_hit": cost if cost > 0 else 0,
        }
        result.update(extra)
        return result

    def _ft_from_my_team(self, team_id: int) -> Optional[Dict]:
        """FPL's own figure from the authenticated my-team endpoint, if any.

        Preferred over the replay because it includes one-off top-ups (e.g.
        the 2024-25 AFCON top-up) that public history cannot show.
        """
        if not self.jwt_token:
            return None
        try:
            transfers = (self.get_my_team(team_id) or {}).get('transfers') or {}
        except Exception as e:
            logger.warning(f"my-team transfers unavailable: {e}")
            return None
        made = transfers.get('made', 0) or 0
        if transfers.get('status') == 'unlimited':
            return self._ft_result(999, made, status="Chip Active", chip_active=True)
        limit = transfers.get('limit')
        if limit is None:
            return None
        return self._ft_result(int(limit), made, cost=transfers.get('cost', 0) or 0)

    def get_free_transfers(self, team_id: int) -> Dict:
        """
        Free transfers for the working gameweek.

        Uses FPL's own figure when logged in; otherwise replays the season's
        public history (entry/{id}/history) from the team's first GW:
          - 1 FT for the GW after the team's first GW
          - each GW: next = min(5, max(0, ft - transfers) + 1)
          - Wildcard / Free Hit GWs keep banked FTs: next = min(5, ft + 1)

        History is used rather than the working GW's picks because picks for
        the next GW 404 until its deadline — the window when users plan.

        Returns:
            Dict with free_transfers (available at the start of the GW),
            remaining_transfers, transfers_made_this_gw, status, banked,
            points_hit.
        """
        unknown = self._ft_result(1, status="Unknown")
        try:
            official = self._ft_from_my_team(team_id)
            if official:
                return official

            bootstrap = self.get_bootstrap_static()
            if not bootstrap:
                return unknown

            # A finished GW stays is_current until the next deadline; in that
            # window the is_next GW is the one being planned.
            working_gw = next(
                (e['id'] for e in bootstrap['events'] if e['is_current'] and not e.get('finished')),
                None
            ) or next((e['id'] for e in bootstrap['events'] if e.get('is_next')), None)
            if not working_gw:
                return unknown

            history = self.get_team_history(team_id)
            if not history or not history.get('current'):
                return unknown

            by_gw = {gw['event']: gw for gw in history['current']}
            chip_by_gw = {c['event']: c['name'] for c in history.get('chips', [])}
            first_gw = min(by_gw)

            if working_gw <= first_gw:
                # Team's first GW: transfers before its first deadline are free.
                return self._ft_result(1, status="First GW")

            ft = 1  # available in the GW after the team's first GW
            for gw in range(first_gw + 1, working_gw):
                made = by_gw.get(gw, {}).get('event_transfers', 0) or 0
                if chip_by_gw.get(gw) in ('wildcard', 'freehit'):
                    ft = min(self.MAX_FREE_TRANSFERS, ft + 1)
                else:
                    ft = min(self.MAX_FREE_TRANSFERS, max(0, ft - made) + 1)

            # Working GW appears in history only once its deadline has passed.
            current = by_gw.get(working_gw, {})
            made = current.get('event_transfers', 0) or 0
            cost = current.get('event_transfers_cost', 0) or 0
            active_chip = chip_by_gw.get(working_gw)

            if active_chip in ('wildcard', 'freehit'):
                label = 'Free Hit' if active_chip == 'freehit' else 'Wildcard'
                return self._ft_result(999, made, status=f"{label} Active",
                                       chip_active=True)

            if made == 0:
                status = "Banked" if ft > 1 else "Normal"
            elif made <= ft:
                status = f"Used {made}/{ft} FT"
            else:
                status = f"-{(made - ft) * 4} pts hit"

            return self._ft_result(ft, made, status=status, cost=cost)

        except Exception as e:
            logger.error(f"Error calculating free transfers: {e}")
            return self._ft_result(1, status="Error")

    def _make_request(self, endpoint: str, params: Optional[Dict] = None, bust_cache: bool = False) -> Optional[Dict]:
        """
        Make a request to the FPL API with error handling and rate limiting

        Args:
            endpoint: API endpoint (e.g., 'bootstrap-static')
            params: Optional query parameters
            bust_cache: If True, add cache-busting parameter

        Returns:
            JSON response as dict, or None if request fails
        """
        url = f"{FPL_BASE_URL}/{endpoint}/"

        # Add cache-busting parameter if requested
        if bust_cache:
            import time as t
            params = params or {}
            params['_cb'] = int(t.time() * 1000)

        try:
            # Add headers to prevent caching
            headers = {}
            if bust_cache:
                headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
                headers['Pragma'] = 'no-cache'

            # Add JWT auth header for authenticated endpoints
            if self.jwt_token:
                headers['x-api-authorization'] = f'Bearer {self.jwt_token}'

            response = self.session.get(url, params=params, headers=headers, timeout=30)
            response.raise_for_status()
            
            # Rate limiting
            time.sleep(REQUEST_DELAY)
            
            return response.json()
            
        except requests.exceptions.HTTPError as e:
            logger.error(f"HTTP error fetching {endpoint}: {e}")
            return None
        except requests.exceptions.RequestException as e:
            logger.error(f"Request error fetching {endpoint}: {e}")
            return None
        except ValueError as e:
            logger.error(f"JSON decode error for {endpoint}: {e}")
            return None
    
    def get_bootstrap_static(self) -> Optional[Dict]:
        """
        Fetch bootstrap-static data (master data with teams, players, gameweeks)

        Returns:
            Dict containing:
            - events: List of gameweeks
            - teams: List of all teams
            - elements: List of all players
            - element_types: Player positions
        """
        # Check cache first
        cache_key = get_cache_key('bootstrap-static')
        cached = get_cached(cache_key)
        if cached:
            return cached

        logger.info("Fetching bootstrap-static data...")
        data = self._make_request('bootstrap-static')

        if data:
            logger.info(f"✅ Fetched {len(data.get('teams', []))} teams, "
                       f"{len(data.get('elements', []))} players, "
                       f"{len(data.get('events', []))} gameweeks")
            # Cache the result
            set_cached(cache_key, data)

        return data
    
    def get_fixtures(self) -> Optional[List[Dict]]:
        """
        Fetch all fixtures for the current season
        
        Returns:
            List of fixture dictionaries
        """
        logger.info("Fetching fixtures...")
        fixtures = self._make_request('fixtures')
        
        if fixtures:
            logger.info(f"✅ Fetched {len(fixtures)} fixtures")
        
        return fixtures
    
    def get_fixtures_by_gameweek(self, gameweek: int) -> Optional[List[Dict]]:
        """
        Fetch fixtures for a specific gameweek
        
        Args:
            gameweek: Gameweek number (1-38)
            
        Returns:
            List of fixture dictionaries for that gameweek
        """
        logger.info(f"Fetching fixtures for gameweek {gameweek}...")
        fixtures = self._make_request('fixtures', params={'event': gameweek})
        
        if fixtures:
            logger.info(f"✅ Fetched {len(fixtures)} fixtures for GW{gameweek}")
        
        return fixtures
    
    def get_player_summary(self, player_id: int) -> Optional[Dict]:
        """
        Fetch detailed stats for a specific player
        
        Args:
            player_id: FPL player ID
            
        Returns:
            Dict containing:
            - history: This season's gameweek stats
            - history_past: Past seasons summary
            - fixtures: Upcoming fixtures
        """
        data = self._make_request(f'element-summary/{player_id}')
        return data
    
    def get_live_gameweek(self, gameweek: int) -> Optional[Dict]:
        """
        Fetch live stats for a specific gameweek
        
        Args:
            gameweek: Gameweek number (1-38)
            
        Returns:
            Dict with live stats for all players in that gameweek
        """
        logger.info(f"Fetching live data for gameweek {gameweek}...")
        data = self._make_request(f'event/{gameweek}/live')
        
        if data:
            logger.info(f"✅ Fetched live data for GW{gameweek}")
        
        return data
    
    def get_all_player_gameweek_stats(self, player_ids: List[int]) -> List[Dict]:
        """
        Fetch gameweek stats for multiple players
        
        Args:
            player_ids: List of FPL player IDs
            
        Returns:
            List of player data with gameweek history
        """
        logger.info(f"Fetching gameweek stats for {len(player_ids)} players...")
        
        all_stats = []
        failed = 0
        
        for i, player_id in enumerate(player_ids, 1):
            data = self.get_player_summary(player_id)
            
            if data and 'history' in data:
                all_stats.append({
                    'player_id': player_id,
                    'history': data['history']
                })
            else:
                failed += 1
            
            # Progress update every 50 players
            if i % 50 == 0:
                logger.info(f"Progress: {i}/{len(player_ids)} players fetched")
                print(f"   {i}/{len(player_ids)} - Success: {i-failed}, Failed: {failed}")
        
        logger.info(f"✅ Fetched stats for {len(all_stats)} players ({failed} failed)")
        print(f"✅ Total: {len(all_stats)} successful, {failed} failed")
        
        return all_stats
    
    def get_current_gameweek(self) -> Optional[int]:
        """
        Get the current active gameweek number
        
        Returns:
            Current gameweek number, or None if not found
        """
        data = self.get_bootstrap_static()
        
        if not data or 'events' not in data:
            return None
        
        # Find current gameweek (is_current=True)
        for event in data['events']:
            if event.get('is_current'):
                return event['id']
        
        # If no current gameweek, return the next one
        for event in data['events']:
            if event.get('is_next'):
                return event['id']
        
        return None
    
    def get_finished_gameweeks(self) -> List[int]:
        """
        Get list of finished gameweek numbers

        Returns:
            List of gameweek numbers that are finished
        """
        data = self.get_bootstrap_static()

        if not data or 'events' not in data:
            return []

        finished = [
            event['id']
            for event in data['events']
            if event.get('finished', False)
        ]

        return finished

    def get_league_standings(self, league_id: int, page: int = 1) -> Optional[Dict]:
        """
        Fetch classic league standings

        Args:
            league_id: FPL league ID
            page: Page number for pagination (50 entries per page)

        Returns:
            Dict containing:
            - league: League info (name, id, etc.)
            - standings: Results with entries (rank, player_name, entry, total, etc.)
            - new_entries: New entries to the league
        """
        logger.info(f"Fetching league {league_id} standings (page {page})...")
        data = self._make_request(f'leagues-classic/{league_id}/standings',
                                  params={'page_standings': page})

        if data:
            results = data.get('standings', {}).get('results', [])
            logger.info(f"✅ Fetched {len(results)} entries from league {league_id}")

        return data

    def get_h2h_league_standings(self, league_id: int, page: int = 1) -> Optional[Dict]:
        """
        Fetch head-to-head league standings

        Args:
            league_id: FPL H2H league ID
            page: Page number for pagination

        Returns:
            Dict containing league info and standings
        """
        logger.info(f"Fetching H2H league {league_id} standings (page {page})...")
        data = self._make_request(f'leagues-h2h/{league_id}/standings',
                                  params={'page_standings': page})

        if data:
            results = data.get('standings', {}).get('results', [])
            logger.info(f"✅ Fetched {len(results)} entries from H2H league {league_id}")

        return data

    def get_cup_status(self, team_id: int) -> Optional[Dict]:
        """
        Fetch FPL Cup status for a team

        Args:
            team_id: FPL team ID

        Returns:
            Dict containing:
            - cup_matches: List of cup matches (with opponent info)
            - cup_status: Overall cup status
            - qualification_event: When they qualified
            - qualification_rank: Rank when they qualified
        """
        logger.info(f"Fetching cup status for team {team_id}...")
        data = self._make_request(f'entry/{team_id}/cup')

        if data:
            matches = data.get('cup_matches', [])
            logger.info(f"✅ Fetched cup status with {len(matches)} matches")

        return data

    def get_entry_leagues(self, team_id: int) -> Optional[List[Dict]]:
        """
        Get all leagues that a team is part of

        Args:
            team_id: FPL team ID

        Returns:
            List of leagues (classic and h2h) from team info
        """
        team_info = self.get_team_info(team_id)
        if not team_info:
            return None

        leagues = []

        # Classic leagues
        classic = team_info.get('leagues', {}).get('classic', [])
        for league in classic:
            leagues.append({
                'id': league.get('id'),
                'name': league.get('name'),
                'type': 'classic',
                'entry_rank': league.get('entry_rank'),
                'entry_last_rank': league.get('entry_last_rank')
            })

        # H2H leagues
        h2h = team_info.get('leagues', {}).get('h2h', [])
        for league in h2h:
            leagues.append({
                'id': league.get('id'),
                'name': league.get('name'),
                'type': 'h2h',
                'entry_rank': league.get('entry_rank'),
                'entry_last_rank': league.get('entry_last_rank')
            })

        return leagues


# Convenience functions for quick access
def fetch_fpl_bootstrap() -> Optional[Dict]:
    """Quick access: Fetch bootstrap-static data"""
    client = FPLAPIClient()
    return client.get_bootstrap_static()


def fetch_fpl_fixtures() -> Optional[List[Dict]]:
    """Quick access: Fetch all fixtures"""
    client = FPLAPIClient()
    return client.get_fixtures()


def fetch_fpl_player_stats(player_ids: List[int]) -> List[Dict]:
    """Quick access: Fetch player gameweek stats"""
    client = FPLAPIClient()
    return client.get_all_player_gameweek_stats(player_ids)


# Test function
if __name__ == '__main__':
    print("=" * 70)
    print("🧪 TESTING FPL API CLIENT")
    print("=" * 70)
    
    client = FPLAPIClient()
    
    # Test 1: Bootstrap
    print("\n1️⃣ Testing bootstrap-static...")
    bootstrap = client.get_bootstrap_static()
    if bootstrap:
        print(f"   ✅ Teams: {len(bootstrap['teams'])}")
        print(f"   ✅ Players: {len(bootstrap['elements'])}")
        print(f"   ✅ Gameweeks: {len(bootstrap['events'])}")
    
    # Test 2: Current gameweek
    print("\n2️⃣ Testing current gameweek...")
    current_gw = client.get_current_gameweek()
    print(f"   ✅ Current gameweek: {current_gw}")
    
    # Test 3: Fixtures
    print("\n3️⃣ Testing fixtures...")
    fixtures = client.get_fixtures()
    if fixtures:
        print(f"   ✅ Total fixtures: {len(fixtures)}")
    
    # Test 4: Single player
    print("\n4️⃣ Testing player summary (Isak - ID 499)...")
    player_data = client.get_player_summary(499)
    if player_data and 'history' in player_data:
        print(f"   ✅ Gameweeks played: {len(player_data['history'])}")
        if player_data['history']:
            gw1 = player_data['history'][0]
            print(f"   ✅ GW1 points: {gw1.get('total_points', 0)}")
    
    print("\n" + "=" * 70)
    print("✅ FPL API CLIENT TEST COMPLETE")
    print("=" * 70)