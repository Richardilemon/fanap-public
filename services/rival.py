"""
Rival Service - Head-to-Head Analysis for FPL
Compare squads against specific opponents for Cup, H2H leagues, and mini-league rivalries.
"""
import os
import logging
from typing import Dict, List, Optional, Tuple
from datetime import datetime

import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts.fpl_api_client import FPLAPIClient

logger = logging.getLogger(__name__)


class RivalService:
    """Service for head-to-head squad analysis"""

    def __init__(self):
        self.fpl_client = FPLAPIClient()

    def get_squad_with_details(self, team_id: int, gameweek: int = None, jwt_token: str = None, validated_team_id: int = None) -> Optional[Dict]:
        """
        Fetch a team's squad with full player details for a gameweek.

        Args:
            team_id: FPL team ID
            gameweek: Gameweek number (defaults to current)
            jwt_token: Optional JWT token for authenticated data (selling prices, bank, FTs)
            validated_team_id: The team ID the JWT was issued for (must match team_id for auth to be used)

        Returns:
            Dict with squad info, picks, captain, etc.
        """
        if gameweek is None:
            gameweek = self.fpl_client.get_current_gameweek()
            if not gameweek:
                return None

        # Get team info
        team_info = self.fpl_client.get_team_info(team_id)
        if not team_info:
            logger.error(f"Could not fetch team info for {team_id}")
            return None

        # Get picks for this gameweek (public endpoint - has GW points/rank)
        picks_data = self.fpl_client.get_team_picks(team_id, gameweek)
        if not picks_data:
            logger.error(f"Could not fetch picks for team {team_id} GW{gameweek}")
            return None

        # If JWT provided, also fetch authenticated my-team data for selling prices & bank.
        # Only use JWT for the team it was issued for (validated_team_id must match).
        my_team_data = None
        if jwt_token and validated_team_id is not None and team_id == validated_team_id:
            try:
                auth_client = FPLAPIClient()
                auth_client.jwt_token = jwt_token
                auth_client.logged_in = True
                my_team_data = auth_client.get_my_team(team_id)
            except Exception as e:
                logger.warning(f"Authenticated my-team fetch failed for {team_id}: {e}")

        # Build selling price lookup from authenticated data
        selling_prices = {}
        purchase_prices = {}
        if my_team_data:
            for pick in my_team_data.get('picks', []):
                pid = pick.get('element')
                selling_prices[pid] = pick.get('selling_price', 0) / 10
                purchase_prices[pid] = pick.get('purchase_price', 0) / 10

        # Get bootstrap for player names
        bootstrap = self.fpl_client.get_bootstrap_static()
        if not bootstrap:
            return None

        # Build player lookup
        players_by_id = {p['id']: p for p in bootstrap.get('elements', [])}
        teams_by_id = {t['id']: t for t in bootstrap.get('teams', [])}

        # Process picks
        picks = picks_data.get('picks', [])
        captain_id = None
        vice_captain_id = None
        processed_picks = []

        for pick in picks:
            player_id = pick['element']
            player = players_by_id.get(player_id, {})
            team = teams_by_id.get(player.get('team'), {})

            if pick.get('is_captain'):
                captain_id = player_id
            if pick.get('is_vice_captain'):
                vice_captain_id = player_id

            pick_data = {
                'player_id': player_id,
                'player_name': player.get('web_name', 'Unknown'),
                'full_name': f"{player.get('first_name', '')} {player.get('second_name', '')}".strip(),
                'team_name': team.get('short_name', 'UNK'),
                'team_id': player.get('team'),
                'position': pick['position'],
                'is_captain': pick.get('is_captain', False),
                'is_vice_captain': pick.get('is_vice_captain', False),
                'multiplier': pick.get('multiplier', 1),
                'element_type': player.get('element_type'),
                'total_points': player.get('total_points', 0),
                'form': float(player.get('form', 0)),
                'selected_by_percent': float(player.get('selected_by_percent', 0)),
                'now_cost': player.get('now_cost', 0) / 10,
            }

            # Add selling/purchase prices from authenticated data
            if player_id in selling_prices:
                pick_data['selling_price'] = selling_prices[player_id]
                pick_data['purchase_price'] = purchase_prices.get(player_id)
                profit = round(pick_data['selling_price'] - pick_data['purchase_price'], 1) if pick_data['purchase_price'] else None
                pick_data['profit'] = profit

            processed_picks.append(pick_data)

        # Entry history for this GW
        entry_history = picks_data.get('entry_history', {})

        # Build result
        result = {
            'team_id': team_id,
            'team_name': team_info.get('name', 'Unknown'),
            'player_name': f"{team_info.get('player_first_name', '')} {team_info.get('player_last_name', '')}".strip(),
            'gameweek': gameweek,
            'total_points': team_info.get('summary_overall_points', 0),
            'overall_rank': team_info.get('summary_overall_rank'),
            'gw_points': entry_history.get('points', 0),
            'gw_rank': entry_history.get('rank'),
            'transfers_made': entry_history.get('event_transfers', 0),
            'transfers_cost': entry_history.get('event_transfers_cost', 0),
            'active_chip': picks_data.get('active_chip'),
            'captain_id': captain_id,
            'vice_captain_id': vice_captain_id,
            'picks': processed_picks,
            'starting_xi': [p for p in processed_picks if p['position'] <= 11],
            'bench': [p for p in processed_picks if p['position'] > 11],
        }

        # Add financial data from authenticated endpoint
        if my_team_data:
            transfers_info = my_team_data.get('transfers', {})
            result['bank'] = transfers_info.get('bank', 0) / 10
            result['free_transfers'] = transfers_info.get('limit')
            result['transfers_made_this_gw'] = transfers_info.get('made', 0)
            result['squad_value'] = sum(p.get('selling_price', p['now_cost']) for p in processed_picks)
            result['is_authenticated'] = True
        else:
            result['is_authenticated'] = False

        return result

    def compare_squads(self, my_squad: Dict, opponent_squad: Dict) -> Dict:
        """
        Compare two squads and calculate differentials.

        Returns:
            Dict with comparison analysis
        """
        my_player_ids = {p['player_id'] for p in my_squad['starting_xi']}
        opp_player_ids = {p['player_id'] for p in opponent_squad['starting_xi']}

        # Shared players (cancel out, no swing)
        shared_ids = my_player_ids & opp_player_ids
        shared_players = [p for p in my_squad['starting_xi'] if p['player_id'] in shared_ids]

        # Players unique to me (my differentials)
        my_diff_ids = my_player_ids - opp_player_ids
        my_differentials = [p for p in my_squad['starting_xi'] if p['player_id'] in my_diff_ids]

        # Players unique to opponent (their differentials)
        opp_diff_ids = opp_player_ids - my_player_ids
        opp_differentials = [p for p in opponent_squad['starting_xi'] if p['player_id'] in opp_diff_ids]

        # Captain comparison
        my_captain = next((p for p in my_squad['picks'] if p['is_captain']), None)
        opp_captain = next((p for p in opponent_squad['picks'] if p['is_captain']), None)

        captain_same = my_captain and opp_captain and my_captain['player_id'] == opp_captain['player_id']

        # Points gap
        points_gap = my_squad['total_points'] - opponent_squad['total_points']

        # Calculate effective ownership between just these two
        # For shared players: EO cancels out
        # For differentials: full swing potential

        swing_players = []
        for p in my_differentials:
            swing_players.append({
                'player_id': p['player_id'],
                'player_name': p['player_name'],
                'team_name': p['team_name'],
                'side': 'mine',
                'form': p['form'],
                'swing_direction': 'positive',  # If they score, I gain
            })
        for p in opp_differentials:
            swing_players.append({
                'player_id': p['player_id'],
                'player_name': p['player_name'],
                'team_name': p['team_name'],
                'side': 'opponent',
                'form': p['form'],
                'swing_direction': 'negative',  # If they score, I lose ground
            })

        # Sort by form (highest risk/reward first)
        swing_players.sort(key=lambda x: x['form'], reverse=True)

        return {
            'shared_players': shared_players,
            'shared_count': len(shared_players),
            'my_differentials': my_differentials,
            'my_differential_count': len(my_differentials),
            'opponent_differentials': opp_differentials,
            'opponent_differential_count': len(opp_differentials),
            'my_captain': my_captain,
            'opponent_captain': opp_captain,
            'captain_same': captain_same,
            'points_gap': points_gap,
            'my_total': my_squad['total_points'],
            'opponent_total': opponent_squad['total_points'],
            'my_rank': my_squad['overall_rank'],
            'opponent_rank': opponent_squad['overall_rank'],
            'swing_players': swing_players,
        }

    def calculate_strategy(self, comparison: Dict) -> Dict:
        """
        Calculate recommended strategy based on comparison.

        Returns:
            Dict with strategy recommendation and reasoning
        """
        points_gap = comparison['points_gap']
        captain_same = comparison['captain_same']
        my_diff_count = comparison['my_differential_count']
        opp_diff_count = comparison['opponent_differential_count']

        # Determine situation
        if points_gap > 100:
            situation = 'comfortable_lead'
        elif points_gap > 30:
            situation = 'modest_lead'
        elif points_gap >= -30:
            situation = 'close_match'
        elif points_gap >= -100:
            situation = 'modest_deficit'
        else:
            situation = 'large_deficit'

        # Strategy recommendation
        if situation == 'comfortable_lead':
            strategy = 'safe'
            strategy_name = 'Protect Your Lead'
            captain_advice = "Match their captain if possible to minimize swing"
            reasoning = f"You're {abs(points_gap)} points ahead. Focus on minimizing variance - don't give them chances to swing."
            risk_level = 'low'
        elif situation == 'modest_lead':
            strategy = 'balanced'
            strategy_name = 'Balanced Approach'
            captain_advice = "Consider matching captain OR a slight differential if confident"
            reasoning = f"You're {abs(points_gap)} points ahead. You can afford some risk but don't need to chase."
            risk_level = 'medium'
        elif situation == 'close_match':
            strategy = 'attack'
            strategy_name = 'Attack Mode'
            captain_advice = "A differential captain could swing the match in your favor"
            reasoning = "It's a tight race. Your differentials are key - look for high-upside picks."
            risk_level = 'medium-high'
        elif situation == 'modest_deficit':
            strategy = 'aggressive'
            strategy_name = 'Aggressive Push'
            captain_advice = "You need a differential captain - don't match them"
            reasoning = f"You're {abs(points_gap)} points behind. You need positive swings to close the gap."
            risk_level = 'high'
        else:
            strategy = 'desperate'
            strategy_name = 'High Risk Required'
            captain_advice = "Go maximum differential - you need big swings to have a chance"
            reasoning = f"You're {abs(points_gap)} points behind. Consider punts and differential captains."
            risk_level = 'very_high'

        # Specific captain recommendation
        my_captain = comparison['my_captain']
        opp_captain = comparison['opponent_captain']

        if captain_same:
            captain_assessment = "Your captains are the same - no swing from captain points"
        else:
            captain_assessment = f"Different captains! You have {my_captain['player_name'] if my_captain else 'None'}, they have {opp_captain['player_name'] if opp_captain else 'None'}"

        return {
            'strategy': strategy,
            'strategy_name': strategy_name,
            'situation': situation,
            'points_gap': points_gap,
            'reasoning': reasoning,
            'captain_advice': captain_advice,
            'captain_assessment': captain_assessment,
            'risk_level': risk_level,
            'key_battles': self._identify_key_battles(comparison),
        }

    def _identify_key_battles(self, comparison: Dict) -> List[Dict]:
        """Identify the key player battles that could decide the matchup"""
        battles = []

        # Captain battle
        if not comparison['captain_same']:
            battles.append({
                'type': 'captain',
                'description': f"{comparison['my_captain']['player_name']} vs {comparison['opponent_captain']['player_name']}",
                'importance': 'critical',
                'note': 'Captain points are doubled - biggest single swing factor'
            })

        # Top differential battles (players with highest form)
        top_swing = comparison['swing_players'][:5]
        for player in top_swing:
            direction = "for you" if player['side'] == 'mine' else "against you"
            battles.append({
                'type': 'differential',
                'description': f"{player['player_name']} ({player['team_name']})",
                'importance': 'high' if player['form'] > 5 else 'medium',
                'note': f"Swings {direction} - Form: {player['form']}"
            })

        return battles

    def get_mini_league_rivals(self, team_id: int, league_id: int = None, range_positions: int = 5) -> List[Dict]:
        """
        Get rivals from mini-leagues (nearby in standings).

        Args:
            team_id: User's FPL team ID
            league_id: Specific league ID (or None to get all leagues)
            range_positions: How many positions above/below to include

        Returns:
            List of rival teams with their info
        """
        # Get user's leagues
        leagues = self.fpl_client.get_entry_leagues(team_id)
        if not leagues:
            return []

        rivals = []

        # If specific league requested, filter to it
        if league_id:
            leagues = [l for l in leagues if l['id'] == league_id]

        for league in leagues:
            # Skip global leagues (they're too big)
            if league['name'] in ['Overall', 'Gameweek 1', 'Second Chance']:
                continue

            league_data = None
            if league['type'] == 'classic':
                league_data = self.fpl_client.get_league_standings(league['id'])
            elif league['type'] == 'h2h':
                league_data = self.fpl_client.get_h2h_league_standings(league['id'])

            if not league_data:
                continue

            standings = league_data.get('standings', {}).get('results', [])
            league_info = league_data.get('league', {})

            # Find user's position
            user_entry = next((e for e in standings if e['entry'] == team_id), None)
            if not user_entry:
                continue

            user_rank = user_entry.get('rank', 0)

            # Get rivals within range
            for entry in standings:
                entry_rank = entry.get('rank', 0)
                if entry['entry'] == team_id:
                    continue

                if abs(entry_rank - user_rank) <= range_positions:
                    rivals.append({
                        'team_id': entry['entry'],
                        'team_name': entry.get('entry_name', 'Unknown'),
                        'player_name': entry.get('player_name', 'Unknown'),
                        'rank': entry_rank,
                        'total_points': entry.get('total', 0),
                        'league_id': league['id'],
                        'league_name': league_info.get('name', league['name']),
                        'league_type': league['type'],
                        'position_diff': entry_rank - user_rank,
                        'is_above': entry_rank < user_rank,
                    })

        # Sort by position difference (closest rivals first)
        rivals.sort(key=lambda x: abs(x['position_diff']))
        return rivals

    def get_cup_opponent(self, team_id: int) -> Optional[Dict]:
        """
        Get FPL Cup opponent if in active cup round.

        Args:
            team_id: User's FPL team ID

        Returns:
            Dict with opponent info or None if not in cup/no active match
        """
        cup_data = self.fpl_client.get_cup_status(team_id)
        if not cup_data:
            return None

        cup_matches = cup_data.get('cup_matches', [])
        if not cup_matches:
            return None

        # Find the most recent/active match
        current_gw = self.fpl_client.get_current_gameweek()

        for match in reversed(cup_matches):  # Most recent first
            # Check if this match is current or upcoming
            match_event = match.get('event')

            # Get opponent entry (could be entry_1 or entry_2)
            entry_1 = match.get('entry_1_entry')
            entry_2 = match.get('entry_2_entry')

            if entry_1 == team_id:
                opponent_id = entry_2
                opponent_name = match.get('entry_2_name', 'Unknown')
                opponent_player = match.get('entry_2_player_name', 'Unknown')
                my_points = match.get('entry_1_points', 0)
                opp_points = match.get('entry_2_points', 0)
            else:
                opponent_id = entry_1
                opponent_name = match.get('entry_1_name', 'Unknown')
                opponent_player = match.get('entry_1_player_name', 'Unknown')
                my_points = match.get('entry_2_points', 0)
                opp_points = match.get('entry_1_points', 0)

            if opponent_id:
                return {
                    'team_id': opponent_id,
                    'team_name': opponent_name,
                    'player_name': opponent_player,
                    'cup_round': match_event,
                    'is_knockout': match.get('is_knockout', True),
                    'my_points': my_points,
                    'opponent_points': opp_points,
                    'winner': match.get('winner'),  # None if not decided
                }

        return None

    def get_h2h_transfer_suggestions(
        self,
        my_team_id: int,
        rival_team_id: int,
        gameweek: int,
        jwt_token: str = None
    ) -> Dict:
        """
        Generate transfer suggestions to gain H2H advantage.

        Returns:
        - match_threats: Rival's high-form differentials to consider matching
        - exploit_gaps: High-form players neither owns (pure differentials)
        - reduce_overlap: Shared low-form players you could sell
        """
        # Get both squads (user's squad with auth for bank/selling prices)
        my_squad = self.get_squad_with_details(my_team_id, gameweek, jwt_token=jwt_token, validated_team_id=my_team_id)
        rival_squad = self.get_squad_with_details(rival_team_id, gameweek)

        if not my_squad or not rival_squad:
            return self._empty_h2h_suggestions()

        # Compare squads
        comparison = self.compare_squads(my_squad, rival_squad)

        # Get bootstrap for player data
        bootstrap = self.fpl_client.get_bootstrap_static()
        players_map = {p['id']: p for p in bootstrap.get('elements', [])}
        teams_map = {t['id']: t['short_name'] for t in bootstrap.get('teams', [])}

        # Bank & selling price info from authenticated data
        bank = my_squad.get('bank')
        selling_price_map = {}
        if my_squad.get('is_authenticated'):
            for p in my_squad.get('picks', []):
                if 'selling_price' in p:
                    selling_price_map[p['player_id']] = p['selling_price']

        # 1. Match Their Threats
        # Rival's differentials with high form that you should consider getting
        match_threats = []
        for player in comparison['opponent_differentials']:
            player_data = players_map.get(player['player_id'], {})
            form = float(player_data.get('form', 0))
            if form >= 5.0:  # High form threshold
                price = player_data.get('now_cost', 0) / 10
                entry = {
                    'player_id': player['player_id'],
                    'player_name': player['player_name'],
                    'team': player['team_name'],
                    'form': form,
                    'price': price,
                    'points': player_data.get('total_points', 0),
                    'reason': 'Rival owns - neutralize threat'
                }
                if bank is not None:
                    entry['affordable'] = price <= bank
                match_threats.append(entry)

        # Sort by form, take top 3
        match_threats = sorted(match_threats, key=lambda x: x['form'], reverse=True)[:3]

        # 2. Exploit Their Gaps
        # High-form players that NEITHER of you own (pure differentials)
        my_player_ids = {p['player_id'] for p in my_squad.get('picks', [])}
        rival_player_ids = {p['player_id'] for p in rival_squad.get('picks', [])}

        exploit_gaps = []
        for pid, player in players_map.items():
            if pid not in my_player_ids and pid not in rival_player_ids:
                form = float(player.get('form', 0))
                if form >= 6.0:  # Strong form threshold
                    team_name = teams_map.get(player.get('team'), 'UNK')
                    price = player.get('now_cost', 0) / 10
                    entry = {
                        'player_id': pid,
                        'player_name': player.get('web_name'),
                        'team': team_name,
                        'form': form,
                        'price': price,
                        'ownership': float(player.get('selected_by_percent', 0)),
                        'points': player.get('total_points', 0),
                        'reason': 'Neither owns - pure swing upside'
                    }
                    if bank is not None:
                        entry['affordable'] = price <= bank
                    exploit_gaps.append(entry)

        # Sort by form, take top 5
        exploit_gaps = sorted(exploit_gaps, key=lambda x: x['form'], reverse=True)[:5]

        # 3. Reduce Dead Weight
        # Shared players with low form that you could swap
        reduce_overlap = []
        for player in comparison['shared_players']:
            player_data = players_map.get(player['player_id'], {})
            form = float(player_data.get('form', 0))
            if form < 4.0:  # Low form = dead weight
                entry = {
                    'player_id': player['player_id'],
                    'player_name': player['player_name'],
                    'team': player['team_name'],
                    'form': form,
                    'price': player_data.get('now_cost', 0) / 10,
                    'reason': 'Both own, low form - 0 swing'
                }
                # Add selling price if available
                if player['player_id'] in selling_price_map:
                    entry['selling_price'] = selling_price_map[player['player_id']]
                reduce_overlap.append(entry)

        # Sort by form ascending (worst first), take top 3
        reduce_overlap = sorted(reduce_overlap, key=lambda x: x['form'])[:3]

        result = {
            'rival_name': rival_squad.get('team_name', 'Rival'),
            'rival_id': rival_team_id,
            'match_threats': match_threats,
            'exploit_gaps': exploit_gaps,
            'reduce_overlap': reduce_overlap,
            'shared_count': comparison['shared_count'],
            'my_differential_count': comparison['my_differential_count'],
            'opponent_differential_count': comparison['opponent_differential_count']
        }

        # Add budget info if authenticated
        if bank is not None:
            result['bank'] = bank
            result['free_transfers'] = my_squad.get('free_transfers')

        return result

    def _empty_h2h_suggestions(self) -> Dict:
        """Return empty H2H suggestions structure"""
        return {
            'rival_name': None,
            'rival_id': None,
            'match_threats': [],
            'exploit_gaps': [],
            'reduce_overlap': [],
            'shared_count': 0,
            'my_differential_count': 0,
            'opponent_differential_count': 0
        }

    def get_rival_context_for_ai(self, my_team_id: int, opponent_team_id: int, gameweek: int = None) -> str:
        """
        Build context string for AI Scout about head-to-head matchup.

        Args:
            my_team_id: User's FPL team ID
            opponent_team_id: Opponent's FPL team ID
            gameweek: Gameweek to analyze

        Returns:
            Formatted string for AI context
        """
        if gameweek is None:
            gameweek = self.fpl_client.get_current_gameweek()

        my_squad = self.get_squad_with_details(my_team_id, gameweek)
        opp_squad = self.get_squad_with_details(opponent_team_id, gameweek)

        if not my_squad or not opp_squad:
            return ""

        comparison = self.compare_squads(my_squad, opp_squad)
        strategy = self.calculate_strategy(comparison)

        context = f"""
=== HEAD-TO-HEAD MATCHUP ===
User: {my_squad['player_name']} ({my_squad['total_points']} pts, Rank #{my_squad['overall_rank']:,})
Opponent: {opp_squad['player_name']} ({opp_squad['total_points']} pts, Rank #{opp_squad['overall_rank']:,})

Points Gap: {'+' if comparison['points_gap'] > 0 else ''}{comparison['points_gap']} pts

SQUAD COMPARISON:
- Shared Players ({comparison['shared_count']}): {', '.join(p['player_name'] for p in comparison['shared_players'])}
- User's Differentials ({comparison['my_differential_count']}): {', '.join(p['player_name'] for p in comparison['my_differentials'])}
- Opponent's Differentials ({comparison['opponent_differential_count']}): {', '.join(p['player_name'] for p in comparison['opponent_differentials'])}

CAPTAIN COMPARISON:
User Captain: {comparison['my_captain']['player_name'] if comparison['my_captain'] else 'None'}
Opponent Captain: {comparison['opponent_captain']['player_name'] if comparison['opponent_captain'] else 'None'}
Same Captain: {'Yes (no swing)' if comparison['captain_same'] else 'No (potential swing!)'}

RECOMMENDED STRATEGY: {strategy['strategy_name']}
Risk Level: {strategy['risk_level']}
Reasoning: {strategy['reasoning']}
Captain Advice: {strategy['captain_advice']}

KEY BATTLES:
"""
        for battle in strategy['key_battles'][:5]:
            context += f"- [{battle['importance'].upper()}] {battle['description']}: {battle['note']}\n"

        return context


# Singleton instance
_rival_service = None


def get_rival_service() -> RivalService:
    """Get singleton RivalService instance"""
    global _rival_service
    if _rival_service is None:
        _rival_service = RivalService()
    return _rival_service


# Test function
if __name__ == '__main__':
    print("=" * 70)
    print("TESTING RIVAL SERVICE")
    print("=" * 70)

    service = RivalService()

    # Test with a sample team ID
    test_team_id = 123456  # Replace with actual team ID

    print("\n1. Testing squad fetch...")
    squad = service.get_squad_with_details(test_team_id)
    if squad:
        print(f"   Team: {squad['team_name']}")
        print(f"   Points: {squad['total_points']}")
        print(f"   Captain: {squad['captain_id']}")
        print(f"   Starting XI: {len(squad['starting_xi'])} players")

    print("\n2. Testing cup opponent...")
    cup_opp = service.get_cup_opponent(test_team_id)
    if cup_opp:
        print(f"   Cup Opponent: {cup_opp['team_name']}")
    else:
        print("   No active cup match")

    print("\n3. Testing mini-league rivals...")
    rivals = service.get_mini_league_rivals(test_team_id)
    if rivals:
        print(f"   Found {len(rivals)} rivals")
        for r in rivals[:3]:
            print(f"   - {r['player_name']} ({r['league_name']}): {'+' if not r['is_above'] else ''}{r['position_diff']} positions")

    print("\n" + "=" * 70)
    print("RIVAL SERVICE TEST COMPLETE")
    print("=" * 70)
