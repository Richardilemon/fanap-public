"""
FPL Analytics Engine - Smart comparison algorithms
No LangChain, just clean Python logic + database queries
AI only used for natural language synthesis when needed
"""
import logging
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)
from dataclasses import dataclass
from enum import Enum
import os


class Strategy(Enum):
    DEFENSIVE = "defensive"
    BALANCED = "balanced"
    AGGRESSIVE = "aggressive"
    DESPERATE = "desperate"


@dataclass
class PlayerComparison:
    """Structured player comparison data"""
    shared_players: List[Dict]
    my_differentials: List[Dict]
    their_differentials: List[Dict]
    overlap_percentage: float
    captain_comparison: Dict
    swing_potential: float  # Max points swing from differentials


@dataclass
class StrategyRecommendation:
    """Structured strategy output"""
    strategy: Strategy
    approach: str
    captain_advice: Dict
    transfer_advice: List[Dict]
    key_battles: Dict
    confidence: float


class FPLAnalytics:
    """
    Core analytics engine for FPL comparisons
    Uses database queries + algorithmic analysis
    """

    def __init__(self, fpl_service=None, fpl_client=None):
        from services.fpl_data import get_fpl_service
        from scripts.fpl_api_client import FPLAPIClient

        self.service = fpl_service or get_fpl_service()
        self.client = fpl_client or FPLAPIClient()
        self._bootstrap_cache = None

    def _get_bootstrap(self) -> Dict:
        """Cached bootstrap data"""
        if self._bootstrap_cache is None:
            self._bootstrap_cache = self.client.get_bootstrap_static()
        return self._bootstrap_cache

    def _build_lookups(self) -> Tuple[Dict, Dict, Dict]:
        """Build player, team, position lookups"""
        bootstrap = self._get_bootstrap()
        players_map = {p['id']: p for p in bootstrap.get('elements', [])}
        teams_map = {t['id']: t for t in bootstrap.get('teams', [])}
        positions_map = {p['id']: p['singular_name_short'] for p in bootstrap.get('element_types', [])}
        return players_map, teams_map, positions_map

    # =========================================================================
    # TEAM COMPARISON ALGORITHMS
    # =========================================================================

    def compare_teams(self, my_picks: List[Dict], their_picks: List[Dict]) -> PlayerComparison:
        """
        Compare two FPL squads for H2H analysis

        Args:
            my_picks: List of picks from get_team_picks()['picks']
            their_picks: List of picks from get_team_picks()['picks']

        Returns:
            PlayerComparison with detailed breakdown
        """
        players_map, teams_map, positions_map = self._build_lookups()

        # Extract player IDs (starting XI only for comparison)
        my_starting = set(p['element'] for p in my_picks if p['position'] <= 11)
        their_starting = set(p['element'] for p in their_picks if p['position'] <= 11)

        my_all = set(p['element'] for p in my_picks)
        their_all = set(p['element'] for p in their_picks)

        # Calculate overlaps
        shared_ids = my_starting & their_starting
        my_diff_ids = my_starting - their_starting
        their_diff_ids = their_starting - my_starting

        # Enrich with player details
        def enrich_player(pid: int, pick_data: Dict = None) -> Dict:
            player = players_map.get(pid, {})
            team = teams_map.get(player.get('team'), {})
            return {
                'id': pid,
                'name': player.get('web_name', 'Unknown'),
                'full_name': f"{player.get('first_name', '')} {player.get('second_name', '')}".strip(),
                'team': team.get('short_name', '???'),
                'team_name': team.get('name', 'Unknown'),
                'position': positions_map.get(player.get('element_type'), '?'),
                'price': player.get('now_cost', 0) / 10,
                'form': float(player.get('form', 0)),
                'total_points': player.get('total_points', 0),
                'ownership': float(player.get('selected_by_percent', 0)),
                'is_captain': pick_data.get('is_captain', False) if pick_data else False,
                'is_vice': pick_data.get('is_vice_captain', False) if pick_data else False,
                'expected_points': self._estimate_expected_points(player),
            }

        # Build pick lookup for captain info
        my_picks_map = {p['element']: p for p in my_picks}
        their_picks_map = {p['element']: p for p in their_picks}

        shared_players = [enrich_player(pid) for pid in shared_ids]
        my_differentials = [enrich_player(pid, my_picks_map.get(pid)) for pid in my_diff_ids]
        their_differentials = [enrich_player(pid, their_picks_map.get(pid)) for pid in their_diff_ids]

        # Sort by expected impact
        my_differentials.sort(key=lambda x: x['expected_points'], reverse=True)
        their_differentials.sort(key=lambda x: x['expected_points'], reverse=True)

        # Captain comparison
        my_captain = next((p for p in my_picks if p.get('is_captain')), None)
        their_captain = next((p for p in their_picks if p.get('is_captain')), None)

        captain_comparison = {
            'my_captain': enrich_player(my_captain['element'], my_captain) if my_captain else None,
            'their_captain': enrich_player(their_captain['element'], their_captain) if their_captain else None,
            'same_captain': my_captain and their_captain and my_captain['element'] == their_captain['element'],
        }

        # Calculate swing potential (sum of expected points from differentials)
        my_swing = sum(p['expected_points'] for p in my_differentials)
        their_swing = sum(p['expected_points'] for p in their_differentials)

        return PlayerComparison(
            shared_players=shared_players,
            my_differentials=my_differentials,
            their_differentials=their_differentials,
            overlap_percentage=(len(shared_ids) / 11) * 100,
            captain_comparison=captain_comparison,
            swing_potential=abs(my_swing - their_swing),
        )

    def _estimate_expected_points(self, player: Dict) -> float:
        """
        Estimate expected points for a player based on form and fixtures
        Simple model: form * minutes_factor
        """
        form = float(player.get('form', 0))
        minutes = player.get('minutes', 0)
        games = max(1, player.get('starts', 1))

        # Minutes factor (1.0 if playing 90, less if rotation risk)
        avg_minutes = minutes / max(games, 1)
        minutes_factor = min(avg_minutes / 90, 1.0)

        # Base expected points from form
        expected = form * minutes_factor

        return round(expected, 2)

    # =========================================================================
    # CAPTAIN PREDICTION
    # =========================================================================

    def predict_captain(self, picks: List[Dict], team_history: Dict = None) -> List[Dict]:
        """
        Predict likely captain choices for a team

        Returns list of predictions sorted by confidence
        """
        players_map, teams_map, positions_map = self._build_lookups()

        # Get fixture difficulty for next GW to inform captain picks
        try:
            fdr_matrix = self.service.get_fixture_difficulty_matrix(1)
            team_fdr = {}
            for td in fdr_matrix.get('teams', []):
                if td.get('fixtures'):
                    fix = td['fixtures'][0]
                    team_fdr[td['short_name']] = {
                        'difficulty': fix.get('difficulty', 3),
                        'is_dgw': fix.get('is_dgw', False),
                        'fixture_count': fix.get('fixture_count', 1),
                        'opponent': fix.get('opponent', '?')
                    }
        except Exception:
            logger.warning("team FDR context failed", exc_info=True)
            team_fdr = {}

        predictions = []

        for pick in picks:
            if pick['position'] > 11:  # Skip bench
                continue

            player = players_map.get(pick['element'], {})
            team = teams_map.get(player.get('team'), {})

            score = 0
            reasons = []

            # Factor 1: Price (premium players more likely to be captained)
            price = player.get('now_cost', 0) / 10
            if price >= 12.0:
                score += 30
                reasons.append(f"Premium asset (${price}m)")
            elif price >= 10.0:
                score += 20
                reasons.append(f"High-value (${price}m)")
            elif price >= 8.0:
                score += 10

            # Factor 2: Form
            form = float(player.get('form', 0))
            if form >= 7.0:
                score += 25
                reasons.append(f"Excellent form ({form})")
            elif form >= 5.0:
                score += 15
                reasons.append(f"Good form ({form})")
            elif form >= 3.0:
                score += 5

            # Factor 3: Ownership (popular = safe captain)
            ownership = float(player.get('selected_by_percent', 0))
            if ownership >= 50:
                score += 20
                reasons.append(f"Very popular ({ownership}% owned)")
            elif ownership >= 30:
                score += 10
                reasons.append(f"Popular ({ownership}% owned)")

            # Factor 4: Position (attackers more likely)
            position = player.get('element_type', 0)
            if position == 4:  # FWD
                score += 15
                reasons.append("Forward (high ceiling)")
            elif position == 3:  # MID
                score += 10

            # Factor 5: Historical captain frequency (if available)
            if team_history:
                captain_count = self._count_historical_captaincies(
                    pick['element'],
                    team_history
                )
                if captain_count >= 3:
                    score += 15
                    reasons.append(f"Captained {captain_count}x this season")

            # Factor 6: Fixture difficulty + DGW
            team_short = team.get('short_name', '')
            fdr_info = team_fdr.get(team_short)
            if fdr_info:
                fdr = fdr_info['difficulty']
                if fdr <= 2:
                    score += 15
                    reasons.append(f"Easy fixture vs {fdr_info['opponent']} (FDR {fdr})")
                elif fdr >= 4:
                    score -= 10
                    reasons.append(f"Tough fixture vs {fdr_info['opponent']} (FDR {fdr})")
                # DGW: massive captain boost — two games doubles the ceiling
                if fdr_info.get('is_dgw'):
                    score += 25
                    reasons.append(f"Double Gameweek ({fdr_info['fixture_count']} games)")

            # Normalize to 0-100
            confidence = min(score, 100)

            predictions.append({
                'player': {
                    'id': pick['element'],
                    'name': player.get('web_name', 'Unknown'),
                    'team': team.get('short_name', '???'),
                    'price': price,
                    'form': form,
                    'ownership': ownership,
                    'position': positions_map.get(position, '?'),
                },
                'confidence': confidence,
                'reasons': reasons,
                'reasoning': self._format_captain_reasoning(confidence, reasons),
            })

        # Sort by confidence
        predictions.sort(key=lambda x: x['confidence'], reverse=True)

        return predictions[:5]  # Top 5 predictions

    def _count_historical_captaincies(self, player_id: int, team_history: Dict) -> int:
        """Count how many times a player was captained"""
        count = 0
        for gw in team_history.get('current', []):
            # This would need actual captain data from each GW
            # For now, return 0 as placeholder
            pass
        return count

    def _format_captain_reasoning(self, confidence: int, reasons: List[str]) -> str:
        """Format captain reasoning into readable text"""
        if not reasons:
            return "Low likelihood"

        prefix = ""
        if confidence >= 70:
            prefix = "Highly likely"
        elif confidence >= 50:
            prefix = "Probable"
        elif confidence >= 30:
            prefix = "Possible"
        else:
            prefix = "Less likely"

        return f"{prefix}: {', '.join(reasons)}"

    # =========================================================================
    # RISK PROFILE ASSESSMENT
    # =========================================================================

    def calculate_risk_profile(self, team_id: int) -> Dict:
        """
        Assess if a manager is risk-taker or template-follower
        Based on transfer history and chip usage
        """
        # Get transfer history
        transfers = self.client.get_team_transfers(team_id) or []
        team_history = self.client.get_team_history(team_id) or {}

        if not transfers:
            return {
                'profile': 'UNKNOWN',
                'score': 50,
                'description': 'Insufficient data',
                'hits_taken': 0,
                'differential_rate': 0,
            }

        players_map, _, _ = self._build_lookups()
        current_gw = self.service.get_current_gameweek()

        # Analyze transfers
        total_transfers = len(transfers)
        hits_taken = 0
        differential_ins = 0
        template_ins = 0

        # Count hits from history
        for gw_data in team_history.get('current', []):
            if gw_data.get('event_transfers_cost', 0) > 0:
                hits_taken += 1

        # Analyze transfer targets
        for transfer in transfers:
            player_in = players_map.get(transfer.get('element_in'), {})
            ownership = float(player_in.get('selected_by_percent', 0))

            if ownership < 10:
                differential_ins += 1
            elif ownership > 30:
                template_ins += 1

        # Calculate risk score (0-100)
        hit_rate = hits_taken / max(current_gw, 1)
        differential_rate = differential_ins / max(total_transfers, 1)
        template_rate = template_ins / max(total_transfers, 1)

        risk_score = 0
        risk_score += hit_rate * 40  # Hits indicate risk-taking
        risk_score += differential_rate * 40  # Differentials indicate risk
        risk_score -= template_rate * 20  # Template picks reduce risk score

        risk_score = max(0, min(100, risk_score * 100))

        # Categorize
        if risk_score > 65:
            profile = "AGGRESSIVE"
            description = "Risk-taker: Takes hits, targets differentials"
        elif risk_score > 35:
            profile = "BALANCED"
            description = "Balanced: Mix of safe and risky moves"
        else:
            profile = "CONSERVATIVE"
            description = "Template follower: Avoids hits, popular picks"

        return {
            'profile': profile,
            'score': round(risk_score, 1),
            'description': description,
            'hits_taken': hits_taken,
            'differential_rate': round(differential_rate * 100, 1),
            'template_rate': round(template_rate * 100, 1),
            'total_transfers': total_transfers,
        }

    # =========================================================================
    # STRATEGY RECOMMENDATION ENGINE
    # =========================================================================

    def generate_h2h_strategy(
        self,
        my_team_id: int,
        their_team_id: int,
        gameweek: int = None
    ) -> StrategyRecommendation:
        """
        Generate comprehensive H2H strategy

        This is the main entry point - orchestrates all analysis
        """
        gw = gameweek or self.service.get_current_gameweek()

        # Fetch team data
        my_picks_data = self.client.get_team_picks(my_team_id, gw)
        their_picks_data = self.client.get_team_picks(their_team_id, gw)
        my_info = self.client.get_team_info(my_team_id)
        their_info = self.client.get_team_info(their_team_id)

        if not all([my_picks_data, their_picks_data, my_info, their_info]):
            return None

        my_picks = my_picks_data.get('picks', [])
        their_picks = their_picks_data.get('picks', [])

        # Run analysis
        comparison = self.compare_teams(my_picks, their_picks)
        their_captain_predictions = self.predict_captain(their_picks)
        their_risk_profile = self.calculate_risk_profile(their_team_id)

        # Points gap
        my_points = my_info.get('summary_overall_points', 0)
        their_points = their_info.get('summary_overall_points', 0)
        points_gap = my_points - their_points

        # Determine strategy
        strategy = self._determine_strategy(points_gap, comparison)

        # Generate captain advice
        captain_advice = self._generate_captain_advice(
            comparison,
            their_captain_predictions,
            strategy
        )

        # Generate transfer advice
        transfer_advice = self._generate_transfer_advice(
            comparison,
            their_risk_profile,
            strategy
        )

        # Identify key battles
        key_battles = self._identify_key_battles(comparison)

        # Confidence based on data quality
        confidence = self._calculate_confidence(
            comparison,
            their_captain_predictions,
            their_risk_profile
        )

        return StrategyRecommendation(
            strategy=strategy,
            approach=self._get_approach_text(strategy, points_gap),
            captain_advice=captain_advice,
            transfer_advice=transfer_advice,
            key_battles=key_battles,
            confidence=confidence,
        )

    def _determine_strategy(self, points_gap: int, comparison: PlayerComparison) -> Strategy:
        """Determine base strategy from points gap and overlap"""

        overlap = comparison.overlap_percentage

        if points_gap > 50:
            return Strategy.DEFENSIVE
        elif points_gap > 20:
            if overlap > 70:
                return Strategy.DEFENSIVE  # High overlap, protect lead
            return Strategy.BALANCED
        elif points_gap > -20:
            return Strategy.BALANCED
        elif points_gap > -50:
            if overlap > 70:
                return Strategy.AGGRESSIVE  # Need to differentiate
            return Strategy.BALANCED
        else:
            return Strategy.DESPERATE

    def _get_approach_text(self, strategy: Strategy, points_gap: int) -> str:
        """Get human-readable approach description"""
        gap_text = f"{'ahead by' if points_gap > 0 else 'behind by'} {abs(points_gap)} points"

        approaches = {
            Strategy.DEFENSIVE: f"You're {gap_text}. Match their captain, minimize variance, protect your lead.",
            Strategy.BALANCED: f"It's close ({gap_text}). Balance safety with calculated risks.",
            Strategy.AGGRESSIVE: f"You're {gap_text}. Target differentials, consider contrarian captain.",
            Strategy.DESPERATE: f"Big gap to close ({gap_text}). Maximum risk needed - differential captain, punts required.",
        }

        return approaches.get(strategy, "Analyze the matchup carefully.")

    def _generate_captain_advice(
        self,
        comparison: PlayerComparison,
        their_predictions: List[Dict],
        strategy: Strategy
    ) -> Dict:
        """Generate captain-specific advice"""

        their_likely_captain = their_predictions[0] if their_predictions else None
        my_captain = comparison.captain_comparison.get('my_captain')
        same_captain = comparison.captain_comparison.get('same_captain', False)

        if strategy == Strategy.DEFENSIVE:
            if same_captain:
                return {
                    'recommendation': f"Keep {my_captain['name']} as captain",
                    'reasoning': "Same captain neutralizes risk - good when ahead",
                    'risk_level': 'LOW',
                }
            elif their_likely_captain:
                their_cap_name = their_likely_captain['player']['name']
                # Check if we own their likely captain
                our_players = [p['name'] for p in comparison.shared_players + comparison.my_differentials]
                if their_cap_name in our_players:
                    return {
                        'recommendation': f"Consider captaining {their_cap_name} to match",
                        'reasoning': f"They'll likely captain {their_cap_name} ({their_likely_captain['confidence']}% confidence)",
                        'risk_level': 'LOW',
                    }
            return {
                'recommendation': "Captain your highest-owned premium",
                'reasoning': "Safe pick when protecting a lead",
                'risk_level': 'LOW',
            }

        elif strategy in [Strategy.AGGRESSIVE, Strategy.DESPERATE]:
            # Find best differential captain option
            best_diff = None
            for diff in comparison.my_differentials:
                if diff['position'] in ['MID', 'FWD'] and diff['form'] >= 4:
                    best_diff = diff
                    break

            if best_diff:
                return {
                    'recommendation': f"Differential captain: {best_diff['name']} ({best_diff['team']})",
                    'reasoning': f"Form: {best_diff['form']}, they don't own - high swing potential",
                    'risk_level': 'HIGH',
                }
            return {
                'recommendation': "Pick highest-ceiling differential you own",
                'reasoning': "Need to make up ground with captain choice",
                'risk_level': 'HIGH',
            }

        else:  # BALANCED
            return {
                'recommendation': "Evaluate risk vs reward based on fixtures",
                'reasoning': "Close matchup - either safe or differential can work",
                'risk_level': 'MEDIUM',
            }

    def _generate_transfer_advice(
        self,
        comparison: PlayerComparison,
        their_risk_profile: Dict,
        strategy: Strategy
    ) -> List[Dict]:
        """Generate transfer recommendations"""

        advice = []

        # Analyze their key differentials as threats
        for diff in comparison.their_differentials[:3]:
            if diff['form'] >= 5 or diff['ownership'] > 20:
                advice.append({
                    'type': 'THREAT',
                    'player': diff['name'],
                    'team': diff['team'],
                    'reason': f"They own {diff['name']} (form: {diff['form']}) - consider matching",
                    'priority': 'HIGH' if diff['form'] >= 6 else 'MEDIUM',
                })

        # Suggest keeping your key differentials
        for diff in comparison.my_differentials[:2]:
            if diff['form'] >= 4:
                advice.append({
                    'type': 'KEEP',
                    'player': diff['name'],
                    'team': diff['team'],
                    'reason': f"Your differential - potential swing player",
                    'priority': 'MEDIUM',
                })

        # Strategy-specific advice
        if strategy == Strategy.DEFENSIVE:
            advice.append({
                'type': 'STRATEGY',
                'player': None,
                'team': None,
                'reason': "Avoid hits - don't take unnecessary risks when ahead",
                'priority': 'HIGH',
            })
        elif strategy == Strategy.DESPERATE:
            advice.append({
                'type': 'STRATEGY',
                'player': None,
                'team': None,
                'reason': "Consider a hit for high-upside differentials",
                'priority': 'HIGH',
            })

        return advice

    def _identify_key_battles(self, comparison: PlayerComparison) -> Dict:
        """Identify the most important differential matchups"""

        # High-value differentials (form > 4 or price > 8)
        your_advantages = [
            {
                'player': p['name'],
                'team': p['team'],
                'form': p['form'],
                'expected': p['expected_points'],
            }
            for p in comparison.my_differentials
            if p['form'] >= 4 or p['price'] >= 8
        ][:3]

        their_advantages = [
            {
                'player': p['name'],
                'team': p['team'],
                'form': p['form'],
                'expected': p['expected_points'],
            }
            for p in comparison.their_differentials
            if p['form'] >= 4 or p['price'] >= 8
        ][:3]

        return {
            'your_advantages': your_advantages,
            'their_advantages': their_advantages,
            'net_expected': sum(p['expected'] for p in your_advantages) - sum(p['expected'] for p in their_advantages),
        }

    def _calculate_confidence(
        self,
        comparison: PlayerComparison,
        captain_predictions: List[Dict],
        risk_profile: Dict
    ) -> float:
        """Calculate confidence in the strategy recommendation"""

        confidence = 50.0  # Base

        # More data = more confidence
        if captain_predictions and captain_predictions[0]['confidence'] > 60:
            confidence += 15

        if risk_profile['profile'] != 'UNKNOWN':
            confidence += 10

        # Higher overlap = more predictable
        if comparison.overlap_percentage > 60:
            confidence += 10

        return min(confidence, 95)

    # =========================================================================
    # DATABASE-BACKED QUERIES (replacing live API calls)
    # =========================================================================

    def get_top_players_by_position(self, position: str = None, limit: int = 5) -> List[Dict]:
        """Get top players from database instead of live API"""
        return self.service.get_top_points(limit=limit * 4)  # Get more, filter by position if needed

    def get_in_form_players(self, min_form: float = 5.0, limit: int = 10) -> List[Dict]:
        """Get players in form from database"""
        # Use hidden gems with high points as proxy for form
        return self.service.get_hidden_gems(max_ownership=100, limit=limit)

    def get_fixture_analysis(self, team_short_name: str, next_n: int = 5) -> List[Dict]:
        """Get fixture difficulty from database"""
        fdr = self.service.get_fixture_difficulty_matrix(next_n)
        for team in fdr.get('teams', []):
            if team['short_name'] == team_short_name:
                return team.get('fixtures', [])
        return []


# =========================================================================
# AI SYNTHESIS LAYER (Claude only when needed)
# =========================================================================

def synthesize_h2h_insight(
    strategy: StrategyRecommendation,
    comparison: PlayerComparison,
    my_team_name: str,
    their_team_name: str
) -> Optional[str]:
    """
    Use Claude to turn structured data into conversational insight
    Only called when natural language explanation is needed
    """
    api_key = os.getenv('ANTHROPIC_API_KEY')
    if not api_key:
        return None

    try:
        import anthropic
        client = anthropic.Anthropic(api_key=api_key)

        # Build minimal, focused context
        context = f"""You are a concise FPL analyst. Synthesize this H2H analysis into 2-3 actionable sentences.

MATCHUP: {my_team_name} vs {their_team_name}

STRATEGY: {strategy.strategy.value.upper()}
APPROACH: {strategy.approach}

CAPTAIN: {strategy.captain_advice['recommendation']}
Reason: {strategy.captain_advice['reasoning']}

YOUR KEY DIFFERENTIALS: {', '.join(p['player'] for p in strategy.key_battles['your_advantages']) or 'None significant'}
THEIR KEY DIFFERENTIALS: {', '.join(p['player'] for p in strategy.key_battles['their_advantages']) or 'None significant'}

OVERLAP: {comparison.overlap_percentage:.0f}%

Be direct. No fluff. Focus on the ONE most important decision."""

        response = client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=200,
            temperature=0.7,
            messages=[{"role": "user", "content": context}]
        )

        return response.content[0].text

    except Exception:
        logger.warning("AI synthesis failed", exc_info=True)
        return None


def get_analytics_service() -> FPLAnalytics:
    """Get shared analytics service instance"""
    return FPLAnalytics()
