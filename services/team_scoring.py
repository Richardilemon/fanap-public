"""
Fanap Team Scoring Service
Computes deterministic, explainable team scores (0-100)
Evaluates squad quality, balance, risk, and flexibility
"""
import os
import logging
from typing import Dict, List, Optional
from dataclasses import dataclass, field
from datetime import datetime
from collections import Counter
from enum import Enum

import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts.fpl_api_client import FPLAPIClient
from services.fpl_data import get_fpl_service

logger = logging.getLogger(__name__)


# =============================================================================
# ENUMS AND DATACLASSES
# =============================================================================

class RiskLevel(Enum):
    """Severity level for insights"""
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


@dataclass
class SquadStrengthBreakdown:
    """Squad Strength component (40% weight)"""
    score: float  # 0-100
    total_xp: float  # Total expected points
    starting_xi_xp: float
    bench_xp: float
    xp_per_gw: float
    avg_fixture_difficulty: float
    details: List[Dict] = field(default_factory=list)


@dataclass
class StructureBalanceBreakdown:
    """Structure & Balance component (25% weight)"""
    score: float  # 0-100
    efficiency_score: float
    bench_score: float
    premium_score: float
    points_per_million: float
    bench_total_points: int
    num_premiums: int
    details: Dict = field(default_factory=dict)


@dataclass
class RiskProfileBreakdown:
    """Risk Profile component (15% weight)"""
    score: float  # 0-100
    injury_risk_count: int
    max_club_stack: int
    differential_count: int
    rotation_risk_count: int
    flags: List[str] = field(default_factory=list)


@dataclass
class OptionalityBreakdown:
    """Optionality & Flexibility component (20% weight)"""
    score: float  # 0-100
    ft_score: float
    bank_score: float
    pivot_score: float
    chip_score: float
    free_transfers: int
    bank_value: float
    affordable_template_count: int
    available_chips: List[str] = field(default_factory=list)
    note: str = ""


@dataclass
class TeamScoreInsight:
    """Single actionable insight"""
    category: str  # 'squad_strength', 'structure', 'risk', 'optionality'
    severity: RiskLevel
    message: str
    action: Optional[str] = None


@dataclass
class FanapTeamScore:
    """Complete team scoring result"""
    score: int  # 0-100 final score
    grade: str  # A+, A, B+, B, C+, C, D, F

    # Component breakdowns
    squad_strength: SquadStrengthBreakdown
    structure: StructureBalanceBreakdown
    risk: RiskProfileBreakdown
    optionality: OptionalityBreakdown

    # Meta
    team_id: Optional[int]
    gameweek: int
    horizon_gws: int
    calculated_at: str

    # Insights (top 5 actionable items)
    insights: List[TeamScoreInsight] = field(default_factory=list)


# =============================================================================
# TEAM SCORING SERVICE
# =============================================================================

class TeamScoringService:
    """
    Fanap Team Scoring Service
    Computes deterministic, explainable team scores (0-100)
    """

    # Component weights
    WEIGHTS = {
        'squad_strength': 0.40,
        'structure': 0.25,
        'risk': 0.15,
        'optionality': 0.20
    }

    # Position mappings
    POSITION_MAP = {1: 'GKP', 2: 'DEF', 3: 'MID', 4: 'FWD'}

    # Position base points (appearance + clean sheet potential)
    POSITION_BASE_POINTS = {'GKP': 3.5, 'DEF': 3.5, 'MID': 2.5, 'FWD': 2.0}

    # Points for goals by position
    GOAL_POINTS = {'GKP': 6, 'DEF': 6, 'MID': 5, 'FWD': 4}

    # Premium threshold (in millions)
    PREMIUM_THRESHOLD = 10.0

    CURRENT_SEASON = '2025-26'

    def __init__(self):
        self.fpl_client = FPLAPIClient()
        self.fpl_service = get_fpl_service()
        self._bootstrap_cache = None
        self._fixtures_cache = None

    # =========================================================================
    # MAIN ENTRY POINT
    # =========================================================================

    def compute_fanap_team_score(
        self,
        team_id: int = None,
        team_data: Dict = None,
        horizon_gws: int = 5
    ) -> FanapTeamScore:
        """
        Main function to compute team score.

        Args:
            team_id: FPL team ID (fetches data if provided)
            team_data: Pre-fetched team data (if no team_id)
            horizon_gws: Number of gameweeks to look ahead (default 5, range 3-8)

        Returns:
            FanapTeamScore with breakdown, score, and insights
        """
        # Clamp horizon
        horizon_gws = max(3, min(8, horizon_gws))

        # Fetch data
        bootstrap = self._get_bootstrap()
        current_gw = self._get_current_gameweek(bootstrap)

        if team_data:
            squad_data = self._process_team_data(team_data, bootstrap)
        elif team_id:
            squad_data = self._fetch_squad_data(team_id, current_gw, bootstrap)
            if not squad_data:
                raise ValueError(f"Could not fetch squad data for team {team_id}")
        else:
            raise ValueError("Must provide either team_id or team_data")

        squad = squad_data['picks']
        entry_history = squad_data.get('entry_history', {})
        active_chip = squad_data.get('active_chip')

        # Get fixtures
        fixtures_matrix = self._get_fixtures_matrix(horizon_gws)

        # Get free transfers and chip info
        if team_id:
            ft_info = self.fpl_client.get_free_transfers(team_id) or {}
            free_transfers = ft_info.get('free_transfers', 1)
            chips = self._get_available_chips(team_id)
        else:
            free_transfers = team_data.get('free_transfers', 1)
            chips = team_data.get('chips', [])

        bank = entry_history.get('bank', 0) / 10  # Convert to millions
        team_value = entry_history.get('value', 1000) / 10

        # Calculate each component
        squad_strength = self._calculate_squad_strength(
            squad, fixtures_matrix, horizon_gws, bootstrap
        )

        structure = self._calculate_structure_balance(
            squad, bank, team_value
        )

        risk = self._calculate_risk_profile(squad)

        optionality = self._calculate_optionality(
            squad, bank, free_transfers, chips, active_chip, bootstrap
        )

        # Weighted final score
        final_score = (
            self.WEIGHTS['squad_strength'] * squad_strength.score +
            self.WEIGHTS['structure'] * structure.score +
            self.WEIGHTS['risk'] * risk.score +
            self.WEIGHTS['optionality'] * optionality.score
        )
        final_score = round(final_score)

        # Generate insights
        insights = self._generate_insights(
            squad_strength, structure, risk, optionality, squad
        )

        return FanapTeamScore(
            score=final_score,
            grade=self._score_to_grade(final_score),
            squad_strength=squad_strength,
            structure=structure,
            risk=risk,
            optionality=optionality,
            team_id=team_id,
            gameweek=current_gw,
            horizon_gws=horizon_gws,
            calculated_at=datetime.now().isoformat(),
            insights=insights
        )

    # =========================================================================
    # COMPONENT CALCULATORS
    # =========================================================================

    def _calculate_squad_strength(
        self,
        squad: List[Dict],
        fixtures_matrix: Dict,
        horizon_gws: int,
        bootstrap: Dict
    ) -> SquadStrengthBreakdown:
        """
        Calculate squad strength score (0-100) based on expected points.
        """
        # Calculate expected points for each player
        player_xps = []
        total_difficulty = 0
        fixture_count = 0

        for player in squad:
            player_fixtures = self._get_player_fixtures(
                player.get('team_id'), fixtures_matrix, horizon_gws
            )
            xp = self._estimate_player_expected_points(
                player, player_fixtures, horizon_gws, bootstrap
            )
            player_xps.append({
                'player_id': player.get('id'),
                'name': player.get('name'),
                'xp': round(xp, 1),
                'position_in_squad': player.get('position_in_squad', 1)
            })

            # Track fixture difficulty
            for fix in player_fixtures:
                total_difficulty += fix.get('difficulty', 3)
                fixture_count += 1

        # Calculate totals
        starting_xi_xp = sum(
            p['xp'] for p in player_xps if p['position_in_squad'] <= 11
        )
        # Bench contributes at reduced rate (rarely plays)
        bench_xp = sum(
            p['xp'] * 0.3 for p in player_xps if p['position_in_squad'] > 11
        )
        total_xp = starting_xi_xp + bench_xp

        avg_difficulty = total_difficulty / max(fixture_count, 1)

        # Normalize to 0-100 scale
        # Benchmarks for 5 GW horizon:
        # Elite squad: 350+ xP (score: 90-100)
        # Strong squad: 300-350 xP (score: 75-90)
        # Average squad: 250-300 xP (score: 60-75)
        # Weak squad: <250 xP (score: <60)
        expected_avg = 50 * horizon_gws  # 250 for 5 GWs
        expected_elite = 70 * horizon_gws  # 350 for 5 GWs

        if total_xp >= expected_elite:
            score = 100
        elif total_xp >= expected_avg:
            score = 60 + ((total_xp - expected_avg) / (expected_elite - expected_avg)) * 40
        else:
            score = max(0, (total_xp / expected_avg) * 60)

        return SquadStrengthBreakdown(
            score=round(min(100, score), 1),
            total_xp=round(total_xp, 1),
            starting_xi_xp=round(starting_xi_xp, 1),
            bench_xp=round(bench_xp, 1),
            xp_per_gw=round(total_xp / horizon_gws, 1),
            avg_fixture_difficulty=round(avg_difficulty, 2),
            details=player_xps
        )

    def _calculate_structure_balance(
        self,
        squad: List[Dict],
        _bank: float,
        _team_value: float
    ) -> StructureBalanceBreakdown:
        """
        Calculate structure & balance score (0-100).
        Components: Budget efficiency (40%), Bench quality (30%), Premium distribution (30%)
        """
        # 1. Budget Efficiency (points per million)
        total_cost = sum(p.get('price', 0) for p in squad)
        total_points = sum(p.get('total_points', 0) for p in squad)
        points_per_million = total_points / max(total_cost, 1)

        # Normalize against league average (~5.5 ppm)
        league_avg_ppm = 5.5
        efficiency_score = min(100, (points_per_million / league_avg_ppm) * 100)

        # 2. Bench Quality
        bench = [p for p in squad if p.get('position_in_squad', 1) > 11]
        bench_total_points = sum(p.get('total_points', 0) for p in bench)

        # Optimal bench: 30-50 total points
        # Weak bench: <20 points
        # Over-invested: >60 points
        if 30 <= bench_total_points <= 50:
            bench_score = 100
        elif bench_total_points < 20:
            bench_score = max(0, (bench_total_points / 20) * 60)
        elif bench_total_points > 60:
            bench_score = max(50, 100 - (bench_total_points - 60) * 2)
        else:
            # 20-30 or 50-60 range
            if bench_total_points < 30:
                bench_score = 60 + ((bench_total_points - 20) / 10) * 40
            else:
                bench_score = 100 - ((bench_total_points - 50) / 10) * 20

        # 3. Premium Distribution
        premiums = [p for p in squad if p.get('price', 0) >= self.PREMIUM_THRESHOLD]
        num_premiums = len(premiums)

        # Ideal: 2-4 premiums
        if 2 <= num_premiums <= 4:
            premium_score = 100
        elif num_premiums < 2:
            premium_score = (num_premiums / 2) * 100
        else:  # >4 premiums
            premium_score = max(50, 100 - (num_premiums - 4) * 15)

        # Combine sub-scores
        structure_score = (
            0.40 * efficiency_score +
            0.30 * bench_score +
            0.30 * premium_score
        )

        return StructureBalanceBreakdown(
            score=round(min(100, structure_score), 1),
            efficiency_score=round(efficiency_score, 1),
            bench_score=round(bench_score, 1),
            premium_score=round(premium_score, 1),
            points_per_million=round(points_per_million, 2),
            bench_total_points=bench_total_points,
            num_premiums=num_premiums,
            details={
                'total_cost': round(total_cost, 1),
                'total_points': total_points,
                'premium_positions': [p.get('position') for p in premiums]
            }
        )

    def _calculate_risk_profile(self, squad: List[Dict]) -> RiskProfileBreakdown:
        """
        Calculate risk profile score (0-100).
        Start at 100, deduct for risk factors. Lower score = higher risk.
        """
        risk_score = 100
        flags = []

        starting_xi = [p for p in squad if p.get('position_in_squad', 1) <= 11]

        # 1. Injury/Rotation Risk
        doubtful_players = []
        for p in starting_xi:
            status = p.get('status', 'a')
            chance = p.get('chance_of_playing')
            if status != 'a' or (chance is not None and chance < 75):
                doubtful_players.append(p)

        if doubtful_players:
            penalty = len(doubtful_players) * 10
            risk_score -= penalty
            names = [p.get('name', 'Unknown') for p in doubtful_players[:3]]
            flags.append(f"{len(doubtful_players)} injury/rotation concern(s): {', '.join(names)}")

        # 2. Club Over-Stacking
        club_counts = Counter(p.get('team_id') for p in starting_xi if p.get('team_id'))
        max_from_one_club = max(club_counts.values()) if club_counts else 0

        if max_from_one_club >= 4:
            penalty = (max_from_one_club - 3) * 8
            risk_score -= penalty
            # Find which club
            stacked_club = [k for k, v in club_counts.items() if v == max_from_one_club][0]
            stacked_players = [p for p in starting_xi if p.get('team_id') == stacked_club]
            club_name = stacked_players[0].get('team_name', 'Unknown') if stacked_players else 'Unknown'
            flags.append(f"{max_from_one_club} players from {club_name} - high variance")

        # 3. Differential Overload (>5 players <10% owned)
        differentials = [p for p in starting_xi if p.get('ownership', 100) < 10.0]
        differential_count = len(differentials)

        if differential_count >= 5:
            penalty = (differential_count - 4) * 6
            risk_score -= penalty
            flags.append(f"{differential_count} differentials (<10% owned) - high risk")

        # 4. Rotation Risk (low minutes)
        rotation_risk = []
        for p in starting_xi:
            minutes = p.get('minutes', 0)
            games = p.get('games_played', 0)
            if games > 0:
                avg_minutes = minutes / games
                if avg_minutes < 70:
                    rotation_risk.append(p)

        if len(rotation_risk) >= 3:
            risk_score -= 10
            flags.append(f"{len(rotation_risk)} rotation-prone players (<70 mins avg)")

        # Floor at 0
        risk_score = max(0, risk_score)

        return RiskProfileBreakdown(
            score=round(risk_score, 1),
            injury_risk_count=len(doubtful_players),
            max_club_stack=max_from_one_club,
            differential_count=differential_count,
            rotation_risk_count=len(rotation_risk),
            flags=flags
        )

    def _calculate_optionality(
        self,
        squad: List[Dict],
        bank: float,
        free_transfers: int,
        chips: List[Dict],
        active_chip: str,
        bootstrap: Dict
    ) -> OptionalityBreakdown:
        """
        Calculate optionality & flexibility score (0-100).
        """
        # Handle active chips
        if active_chip == 'wildcard':
            return OptionalityBreakdown(
                score=100,
                ft_score=100,
                bank_score=100,
                pivot_score=100,
                chip_score=100,
                free_transfers=999,
                bank_value=bank,
                affordable_template_count=0,
                available_chips=[],
                note='Wildcard active - unlimited flexibility'
            )
        elif active_chip == 'freehit':
            return OptionalityBreakdown(
                score=100,
                ft_score=100,
                bank_score=100,
                pivot_score=100,
                chip_score=100,
                free_transfers=999,
                bank_value=bank,
                affordable_template_count=0,
                available_chips=[],
                note='Free Hit active - temporary team'
            )

        # 1. Free Transfers Score (30%)
        if free_transfers >= 2:
            ft_score = 100
        elif free_transfers == 1:
            ft_score = 70
        else:
            ft_score = 30

        # 2. Bank Balance Score (25%)
        if bank >= 2.0:
            bank_score = 100
        elif bank >= 1.0:
            bank_score = 70 + (bank - 1.0) * 30
        elif bank >= 0.5:
            bank_score = 50 + (bank - 0.5) * 40
        else:
            bank_score = max(0, bank * 100)

        # 3. Pivot Potential (25%)
        # Can user afford top template players?
        template_players = self._get_template_players(bootstrap)
        team_player_ids = {p.get('id') for p in squad}

        missing_template = [
            p for p in template_players
            if p['id'] not in team_player_ids
        ]

        # Calculate max affordable price per position
        affordable_count = 0
        for target in missing_template[:10]:  # Check top 10
            target_position = self.POSITION_MAP.get(target.get('element_type'), 'MID')
            same_position = [
                p for p in squad
                if p.get('position') == target_position
            ]
            if same_position:
                cheapest = min(p.get('price', 0) for p in same_position)
                available_funds = bank + cheapest
                target_price = target.get('now_cost', 0) / 10
                if available_funds >= target_price:
                    affordable_count += 1

        if affordable_count >= 5:
            pivot_score = 100
        elif affordable_count >= 3:
            pivot_score = 70 + (affordable_count - 3) * 15
        elif affordable_count >= 1:
            pivot_score = 40 + (affordable_count - 1) * 15
        else:
            pivot_score = 40

        # 4. Chip Availability (20%)
        available_chips = [
            c.get('name', c.get('chip_name', 'unknown'))
            for c in chips
            if c.get('available', True) and not c.get('used', False)
        ]
        chip_score = min(100, len(available_chips) * 25)

        # Combine sub-scores
        optionality_score = (
            0.30 * ft_score +
            0.25 * bank_score +
            0.25 * pivot_score +
            0.20 * chip_score
        )

        return OptionalityBreakdown(
            score=round(min(100, optionality_score), 1),
            ft_score=round(ft_score, 1),
            bank_score=round(bank_score, 1),
            pivot_score=round(pivot_score, 1),
            chip_score=round(chip_score, 1),
            free_transfers=free_transfers,
            bank_value=round(bank, 1),
            affordable_template_count=affordable_count,
            available_chips=available_chips
        )

    # =========================================================================
    # EXPECTED POINTS CALCULATION
    # =========================================================================

    def _estimate_player_expected_points(
        self,
        player: Dict,
        fixtures: List[Dict],
        horizon_gws: int,
        _bootstrap: Dict
    ) -> float:
        """
        Estimate expected points using xG/xA data, fixtures, and form.
        """
        if not fixtures:
            # No fixtures - use simple form-based estimate
            return self._fallback_form_estimate(player, horizon_gws)

        # Get historical xG/xA data
        xgi_data = self._get_player_historical_xgi(player.get('id'), player.get('name'))

        if xgi_data and xgi_data.get('games', 0) >= 2:
            return self._xgi_based_estimate(player, fixtures, xgi_data, horizon_gws)
        else:
            return self._fallback_form_estimate(player, horizon_gws)

    def _xgi_based_estimate(
        self,
        player: Dict,
        fixtures: List[Dict],
        xgi_data: Dict,
        horizon_gws: int
    ) -> float:
        """
        Calculate expected points using xG/xA data.
        """
        position = player.get('position', 'MID')
        avg_xg = xgi_data.get('avg_xg', 0)
        avg_xa = xgi_data.get('avg_xa', 0)
        avg_minutes = xgi_data.get('avg_minutes', 60)

        # Minutes probability (0-1)
        minutes_factor = min(avg_minutes / 90, 1.0)

        # Apply chance of playing penalty
        chance = player.get('chance_of_playing')
        if chance is not None and chance < 100:
            minutes_factor *= (chance / 100)

        # Position base points
        base_points = self.POSITION_BASE_POINTS.get(position, 2.5)

        # xGI contribution (goals worth ~6 for def/mid, ~4 for fwd; assists ~3)
        goal_pts = self.GOAL_POINTS.get(position, 5)
        xgi_points = (avg_xg * goal_pts) + (avg_xa * 3)

        total_xp = 0
        for fixture in fixtures[:horizon_gws]:
            gw_xp = base_points + xgi_points

            # Fixture difficulty modifier
            fdr = fixture.get('difficulty', 3)
            if fdr <= 2:
                fdr_modifier = 1.25
            elif fdr == 3:
                fdr_modifier = 1.0
            elif fdr == 4:
                fdr_modifier = 0.85
            else:  # 5
                fdr_modifier = 0.75

            # Home/away modifier
            venue = fixture.get('venue', 'A')
            venue_modifier = 1.10 if venue == 'H' else 0.95

            gw_xp *= fdr_modifier * venue_modifier * minutes_factor
            total_xp += gw_xp

        return total_xp

    def _fallback_form_estimate(self, player: Dict, horizon_gws: int) -> float:
        """
        Fallback estimate when no xG data available.
        Uses form and points per game.
        """
        form = float(player.get('form', 0) or 0)
        total_points = player.get('total_points', 0)
        games = player.get('games_played', 0)

        if games > 0:
            ppg = total_points / games
        elif form > 0:
            ppg = form
        else:
            # Absolute fallback based on price
            price = player.get('price', 5)
            ppg = max(2, price * 0.4)  # Rough heuristic

        # Apply chance of playing penalty
        chance = player.get('chance_of_playing')
        if chance is not None and chance < 100:
            ppg *= (chance / 100)

        return ppg * horizon_gws

    def _get_player_historical_xgi(
        self,
        _player_id: int,
        player_name: str
    ) -> Optional[Dict]:
        """
        Fetch xG/xA from player_gameweek_stats table (last 5 GWs).
        """
        try:
            query = f"""
                SELECT
                    AVG(expected_goals) as avg_xg,
                    AVG(expected_assists) as avg_xa,
                    AVG(minutes) as avg_minutes,
                    COUNT(*) FILTER (WHERE minutes > 0) as games
                FROM player_gameweek_stats
                WHERE player_name = %s
                  AND season = %s
                  AND gameweek >= (
                      SELECT MAX(gameweek) - 5
                      FROM player_gameweek_stats
                      WHERE season = %s
                  )
            """
            result = self.fpl_service.execute_query(
                query,
                (player_name, self.CURRENT_SEASON, self.CURRENT_SEASON)
            )
            if result and result[0]:
                data = result[0]
                return {
                    'avg_xg': float(data.get('avg_xg') or 0),
                    'avg_xa': float(data.get('avg_xa') or 0),
                    'avg_minutes': float(data.get('avg_minutes') or 0),
                    'games': int(data.get('games') or 0)
                }
        except Exception as e:
            logger.warning(f"Could not fetch xGI data for {player_name}: {e}")

        return None

    # =========================================================================
    # INSIGHTS GENERATION
    # =========================================================================

    def _generate_insights(
        self,
        squad_strength: SquadStrengthBreakdown,
        structure: StructureBalanceBreakdown,
        risk: RiskProfileBreakdown,
        optionality: OptionalityBreakdown,
        _squad: List[Dict]
    ) -> List[TeamScoreInsight]:
        """
        Generate top actionable insights from score breakdown.
        """
        insights = []

        # Squad Strength Insights
        if squad_strength.score >= 80:
            insights.append(TeamScoreInsight(
                category='squad_strength',
                severity=RiskLevel.LOW,
                message="Strong squad with good expected returns"
            ))
        elif squad_strength.score >= 60:
            insights.append(TeamScoreInsight(
                category='squad_strength',
                severity=RiskLevel.MEDIUM,
                message="Solid squad foundation"
            ))
        else:
            insights.append(TeamScoreInsight(
                category='squad_strength',
                severity=RiskLevel.HIGH,
                message="Squad lacks consistent point threats",
                action="Consider upgrading key positions"
            ))

        # Fixture difficulty insight
        if squad_strength.avg_fixture_difficulty <= 2.5:
            insights.append(TeamScoreInsight(
                category='squad_strength',
                severity=RiskLevel.LOW,
                message="Favorable fixtures ahead"
            ))
        elif squad_strength.avg_fixture_difficulty >= 3.5:
            insights.append(TeamScoreInsight(
                category='squad_strength',
                severity=RiskLevel.MEDIUM,
                message="Tough fixture run coming up",
                action="Consider defensive assets or bench cover"
            ))

        # Structure Insights
        if structure.bench_score < 50:
            insights.append(TeamScoreInsight(
                category='structure',
                severity=RiskLevel.HIGH,
                message="Weak bench - limited rotation cover",
                action="Invest in at least one playing bench option"
            ))

        if structure.num_premiums < 2:
            insights.append(TeamScoreInsight(
                category='structure',
                severity=RiskLevel.MEDIUM,
                message="Lacking premium assets for ceiling",
                action="Consider adding a premium captain option"
            ))
        elif structure.num_premiums > 4:
            insights.append(TeamScoreInsight(
                category='structure',
                severity=RiskLevel.MEDIUM,
                message="Too many premiums - depth compromised"
            ))

        if structure.efficiency_score < 60:
            insights.append(TeamScoreInsight(
                category='structure',
                severity=RiskLevel.MEDIUM,
                message=f"Low value efficiency ({structure.points_per_million:.1f} pts/m vs 5.5 avg)",
                action="Look for better value picks"
            ))

        # Risk Insights
        for flag in risk.flags[:2]:  # Top 2 risk flags
            insights.append(TeamScoreInsight(
                category='risk',
                severity=RiskLevel.HIGH if risk.score < 70 else RiskLevel.MEDIUM,
                message=flag
            ))

        # Optionality Insights
        if optionality.note:
            insights.append(TeamScoreInsight(
                category='optionality',
                severity=RiskLevel.LOW,
                message=optionality.note
            ))
        else:
            if optionality.bank_score < 50:
                insights.append(TeamScoreInsight(
                    category='optionality',
                    severity=RiskLevel.MEDIUM,
                    message=f"Low flexibility - only {optionality.bank_value}m in bank",
                    action="Consider downgrading to free up funds"
                ))

            if optionality.ft_score < 50:
                insights.append(TeamScoreInsight(
                    category='optionality',
                    severity=RiskLevel.MEDIUM,
                    message="No free transfers remaining"
                ))

            if optionality.pivot_score < 50:
                insights.append(TeamScoreInsight(
                    category='optionality',
                    severity=RiskLevel.MEDIUM,
                    message="Hard to pivot to template players - price locked",
                    action="May need multiple transfers to reach key targets"
                ))

        # Sort by severity and limit to 5
        severity_order = {RiskLevel.CRITICAL: 0, RiskLevel.HIGH: 1, RiskLevel.MEDIUM: 2, RiskLevel.LOW: 3}
        insights.sort(key=lambda x: severity_order.get(x.severity, 3))

        return insights[:5]

    # =========================================================================
    # HELPER METHODS
    # =========================================================================

    def _get_bootstrap(self) -> Dict:
        """Get cached bootstrap data"""
        if self._bootstrap_cache is None:
            self._bootstrap_cache = self.fpl_client.get_bootstrap_static() or {}
        return self._bootstrap_cache

    def _get_current_gameweek(self, bootstrap: Dict) -> int:
        """Get current gameweek from bootstrap"""
        events = bootstrap.get('events', [])
        for event in events:
            if event.get('is_current'):
                return event.get('id', 1)
        # Fallback: find first unfinished
        for event in events:
            if not event.get('finished'):
                return event.get('id', 1)
        return 1

    def _fetch_squad_data(
        self,
        team_id: int,
        gameweek: int,
        bootstrap: Dict
    ) -> Optional[Dict]:
        """
        Fetch squad data and enrich with player details.
        Following pattern from rival.py
        """
        picks_data = self.fpl_client.get_team_picks(team_id, gameweek)
        if not picks_data:
            return None

        players_by_id = {p['id']: p for p in bootstrap.get('elements', [])}
        teams_by_id = {t['id']: t for t in bootstrap.get('teams', [])}

        enriched_picks = []
        for pick in picks_data.get('picks', []):
            player_id = pick['element']
            player = players_by_id.get(player_id, {})
            team = teams_by_id.get(player.get('team'), {})

            enriched_picks.append({
                'id': player_id,
                'name': player.get('web_name', 'Unknown'),
                'team_id': player.get('team'),
                'team_name': team.get('short_name', 'UNK'),
                'position': self.POSITION_MAP.get(player.get('element_type'), 'MID'),
                'position_in_squad': pick['position'],
                'price': player.get('now_cost', 0) / 10,
                'total_points': player.get('total_points', 0),
                'form': float(player.get('form', 0) or 0),
                'ownership': float(player.get('selected_by_percent', 0) or 0),
                'status': player.get('status', 'a'),
                'chance_of_playing': player.get('chance_of_playing_next_round'),
                'minutes': player.get('minutes', 0),
                'games_played': player.get('starts', 0) or (player.get('minutes', 0) // 45),
                'is_captain': pick.get('is_captain', False),
                'is_vice_captain': pick.get('is_vice_captain', False),
            })

        return {
            'picks': enriched_picks,
            'entry_history': picks_data.get('entry_history', {}),
            'active_chip': picks_data.get('active_chip'),
        }

    def _process_team_data(self, team_data: Dict, bootstrap: Dict) -> Dict:
        """
        Process manually provided team_data into standard format.
        """
        if 'picks' in team_data and team_data['picks']:
            first_pick = team_data['picks'][0]
            if 'name' in first_pick:
                # Already enriched format
                return team_data

        # Need to enrich from picks
        players_by_id = {p['id']: p for p in bootstrap.get('elements', [])}
        teams_by_id = {t['id']: t for t in bootstrap.get('teams', [])}

        enriched_picks = []
        for pick in team_data.get('picks', []):
            player_id = pick.get('element', pick.get('id'))
            player = players_by_id.get(player_id, {})
            team = teams_by_id.get(player.get('team'), {})

            enriched_picks.append({
                'id': player_id,
                'name': player.get('web_name', 'Unknown'),
                'team_id': player.get('team'),
                'team_name': team.get('short_name', 'UNK'),
                'position': self.POSITION_MAP.get(player.get('element_type'), 'MID'),
                'position_in_squad': pick.get('position', 1),
                'price': player.get('now_cost', 0) / 10,
                'total_points': player.get('total_points', 0),
                'form': float(player.get('form', 0) or 0),
                'ownership': float(player.get('selected_by_percent', 0) or 0),
                'status': player.get('status', 'a'),
                'chance_of_playing': player.get('chance_of_playing_next_round'),
                'minutes': player.get('minutes', 0),
                'games_played': player.get('starts', 0) or (player.get('minutes', 0) // 45),
                'is_captain': pick.get('is_captain', False),
                'is_vice_captain': pick.get('is_vice_captain', False),
            })

        return {
            'picks': enriched_picks,
            'entry_history': team_data.get('entry_history', {}),
            'active_chip': team_data.get('active_chip'),
        }

    def _get_fixtures_matrix(self, horizon: int) -> Dict:
        """Get fixture difficulty matrix for all teams"""
        if self._fixtures_cache is None:
            try:
                self._fixtures_cache = self.fpl_service.get_fixture_difficulty_matrix(horizon)
            except Exception as e:
                logger.warning(f"Could not fetch fixtures matrix: {e}")
                self._fixtures_cache = {'teams': []}
        return self._fixtures_cache

    def _get_player_fixtures(
        self,
        team_id: int,
        fixtures_matrix: Dict,
        horizon: int
    ) -> List[Dict]:
        """Get upcoming fixtures for a player's team"""
        if not team_id or not fixtures_matrix:
            return []

        for team in fixtures_matrix.get('teams', []):
            if team.get('team_id') == team_id or team.get('id') == team_id:
                return team.get('fixtures', [])[:horizon]

        return []

    def _get_template_players(self, bootstrap: Dict, top_n: int = 15) -> List[Dict]:
        """Get template players (highest owned)"""
        elements = bootstrap.get('elements', [])
        sorted_by_ownership = sorted(
            elements,
            key=lambda x: float(x.get('selected_by_percent', 0) or 0),
            reverse=True
        )
        return sorted_by_ownership[:top_n]

    def _get_available_chips(self, team_id: int) -> List[Dict]:
        """Get available chips for a team"""
        try:
            history = self.fpl_client.get_team_history(team_id)
            if history:
                chips = history.get('chips', [])
                # Mark used chips
                for chip in chips:
                    chip['available'] = chip.get('event') is None
                return chips
        except Exception as e:
            logger.warning(f"Could not fetch chip history: {e}")

        return []

    def _score_to_grade(self, score: float) -> str:
        """Convert 0-100 score to letter grade"""
        if score >= 90:
            return 'A+'
        elif score >= 80:
            return 'A'
        elif score >= 75:
            return 'B+'
        elif score >= 70:
            return 'B'
        elif score >= 65:
            return 'C+'
        elif score >= 60:
            return 'C'
        elif score >= 50:
            return 'D'
        else:
            return 'F'


# =============================================================================
# HELPER FUNCTION FOR AI ASSISTANT
# =============================================================================

def explain_fanap_score(team_id: int) -> str:
    """
    Generate conversational explanation of team score.
    For AI assistant to use in chat responses.
    """
    service = get_team_scoring_service()
    result = service.compute_fanap_team_score(team_id=team_id)

    score = result.score
    grade = result.grade

    # Determine overall assessment
    if score >= 80:
        assessment = "excellent"
    elif score >= 70:
        assessment = "solid"
    elif score >= 60:
        assessment = "decent"
    else:
        assessment = "needs improvement"

    # Build explanation
    explanation = f"Your team scores {score}/100 ({grade}) - {assessment}. "

    # Add component highlights
    squad_score = round(result.squad_strength.score)
    structure_score = round(result.structure.score)
    risk_score = round(result.risk.score)

    explanation += f"Squad strength: {squad_score}/100. "

    if structure_score < 60:
        explanation += f"Structure needs work ({structure_score}/100). "

    if risk_score < 70:
        explanation += f"Carrying some risk ({risk_score}/100). "

    # Add top 2 insights
    if result.insights:
        insight_msgs = [i.message for i in result.insights[:2]]
        explanation += " ".join(insight_msgs)

    return explanation


# =============================================================================
# SINGLETON ACCESSOR
# =============================================================================

_team_scoring_service = None


def get_team_scoring_service() -> TeamScoringService:
    """Get singleton TeamScoringService instance"""
    global _team_scoring_service
    if _team_scoring_service is None:
        _team_scoring_service = TeamScoringService()
    return _team_scoring_service


def clear_scoring_cache():
    """Clear cached data in the scoring service so next call uses fresh data."""
    global _team_scoring_service
    if _team_scoring_service is not None:
        _team_scoring_service._bootstrap_cache = None
        _team_scoring_service._fixtures_cache = None
