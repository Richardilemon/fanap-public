"""
Tests for Fanap Team Scoring Service
"""
import pytest
from unittest.mock import Mock, patch, MagicMock
import os
import sys

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# =============================================================================
# DATACLASS TESTS
# =============================================================================

class TestDataclasses:
    """Test dataclass definitions"""

    def test_fanap_team_score_creation(self):
        """FanapTeamScore should be creatable with required fields"""
        from services.team_scoring import (
            FanapTeamScore, SquadStrengthBreakdown, StructureBalanceBreakdown,
            RiskProfileBreakdown, OptionalityBreakdown
        )

        squad_strength = SquadStrengthBreakdown(
            score=75.0, total_xp=300.0, starting_xi_xp=280.0,
            bench_xp=20.0, xp_per_gw=60.0, avg_fixture_difficulty=2.8
        )
        structure = StructureBalanceBreakdown(
            score=70.0, efficiency_score=80.0, bench_score=60.0,
            premium_score=70.0, points_per_million=5.5,
            bench_total_points=40, num_premiums=3
        )
        risk = RiskProfileBreakdown(
            score=85.0, injury_risk_count=0, max_club_stack=3,
            differential_count=2, rotation_risk_count=1
        )
        optionality = OptionalityBreakdown(
            score=80.0, ft_score=100.0, bank_score=70.0,
            pivot_score=75.0, chip_score=75.0, free_transfers=2,
            bank_value=1.5, affordable_template_count=4
        )

        result = FanapTeamScore(
            score=76,
            grade='B+',
            squad_strength=squad_strength,
            structure=structure,
            risk=risk,
            optionality=optionality,
            team_id=12345,
            gameweek=20,
            horizon_gws=5,
            calculated_at='2025-01-15T10:00:00'
        )

        assert result.score == 76
        assert result.grade == 'B+'
        assert result.squad_strength.score == 75.0


# =============================================================================
# SQUAD STRENGTH TESTS
# =============================================================================

class TestSquadStrength:
    """Tests for squad strength component"""

    def test_strong_squad_high_score(self, service_with_mocks, mock_strong_team_picks, mock_bootstrap, mock_fixtures_matrix):
        """Strong squad should score high on strength"""
        service, mock_client, mock_fpl_service = service_with_mocks

        # Setup mocks
        mock_client.get_team_picks.return_value = mock_strong_team_picks
        mock_client.get_free_transfers.return_value = {'free_transfers': 2}

        result = service.compute_fanap_team_score(team_id=12345, horizon_gws=5)

        # Strong squad should score well on strength
        assert result.squad_strength.score >= 50
        assert result.squad_strength.total_xp > 0
        assert result.squad_strength.starting_xi_xp > result.squad_strength.bench_xp

    def test_expected_points_calculation(self, service_with_mocks, mock_bootstrap, mock_fixtures_matrix):
        """Expected points should account for xG/xA and fixtures"""
        service, _, _ = service_with_mocks

        # Create player data
        player = {
            'id': 1,
            'name': 'Haaland',
            'team_id': 11,
            'position': 'FWD',
            'form': 8.5,
            'total_points': 150,
            'games_played': 10,
            'chance_of_playing': None,
            'status': 'a'
        }

        fixtures = [
            {'gameweek': 21, 'opponent': 'EVE', 'difficulty': 2, 'venue': 'H'},
            {'gameweek': 22, 'opponent': 'BOU', 'difficulty': 2, 'venue': 'A'},
        ]

        xp = service._estimate_player_expected_points(player, fixtures, 2, mock_bootstrap)

        # Should return positive expected points
        assert xp > 0
        # Easy fixtures should boost expected points
        assert xp > 5  # Should be decent for 2 GWs

    def test_no_fixtures_fallback(self, service_with_mocks, mock_bootstrap):
        """Should handle missing fixtures gracefully"""
        service, _, _ = service_with_mocks

        player = {
            'id': 1,
            'name': 'Haaland',
            'form': 8.5,
            'total_points': 150,
            'games_played': 10,
            'price': 14.5,
            'chance_of_playing': None
        }

        xp = service._estimate_player_expected_points(player, [], 5, mock_bootstrap)

        # Should still return expected points using fallback
        assert xp > 0


# =============================================================================
# STRUCTURE BALANCE TESTS
# =============================================================================

class TestStructureBalance:
    """Tests for structure & balance component"""

    def test_budget_efficiency_calculation(self, service_with_mocks, mock_bootstrap):
        """Budget efficiency should reward high points per million"""
        service, _, _ = service_with_mocks

        # High efficiency squad
        efficient_squad = [
            {'price': 5.0, 'total_points': 100, 'position_in_squad': 1},
            {'price': 5.0, 'total_points': 90, 'position_in_squad': 2},
        ]

        # Low efficiency squad
        inefficient_squad = [
            {'price': 12.0, 'total_points': 50, 'position_in_squad': 1},
            {'price': 10.0, 'total_points': 40, 'position_in_squad': 2},
        ]

        eff_result = service._calculate_structure_balance(efficient_squad, 0, 10)
        ineff_result = service._calculate_structure_balance(inefficient_squad, 0, 22)

        # Efficient should score higher
        assert eff_result.efficiency_score > ineff_result.efficiency_score
        assert eff_result.points_per_million > ineff_result.points_per_million

    def test_bench_quality_scoring(self, service_with_mocks):
        """Bench quality should penalize weak and over-invested benches"""
        service, _, _ = service_with_mocks

        # Optimal bench (30-50 points)
        optimal_squad = [
            {'price': 10.0, 'total_points': 100, 'position_in_squad': i}
            for i in range(1, 12)
        ] + [
            {'price': 4.5, 'total_points': 10, 'position_in_squad': 12},  # 40 total
            {'price': 4.5, 'total_points': 10, 'position_in_squad': 13},
            {'price': 4.5, 'total_points': 10, 'position_in_squad': 14},
            {'price': 4.5, 'total_points': 10, 'position_in_squad': 15},
        ]

        # Weak bench (<20 points)
        weak_squad = [
            {'price': 10.0, 'total_points': 100, 'position_in_squad': i}
            for i in range(1, 12)
        ] + [
            {'price': 4.0, 'total_points': 2, 'position_in_squad': 12},  # 8 total
            {'price': 4.0, 'total_points': 2, 'position_in_squad': 13},
            {'price': 4.0, 'total_points': 2, 'position_in_squad': 14},
            {'price': 4.0, 'total_points': 2, 'position_in_squad': 15},
        ]

        optimal_result = service._calculate_structure_balance(optimal_squad, 0, 100)
        weak_result = service._calculate_structure_balance(weak_squad, 0, 100)

        assert optimal_result.bench_score > weak_result.bench_score

    def test_premium_distribution(self, service_with_mocks):
        """Should reward 2-4 premiums, penalize too few or too many"""
        service, _, _ = service_with_mocks

        # 3 premiums (ideal)
        ideal_squad = [
            {'price': 14.5, 'total_points': 150, 'position_in_squad': 1},
            {'price': 13.0, 'total_points': 120, 'position_in_squad': 2},
            {'price': 11.0, 'total_points': 100, 'position_in_squad': 3},
        ] + [
            {'price': 5.0, 'total_points': 50, 'position_in_squad': i}
            for i in range(4, 16)
        ]

        # 1 premium (too few)
        few_squad = [
            {'price': 14.5, 'total_points': 150, 'position_in_squad': 1},
        ] + [
            {'price': 6.0, 'total_points': 60, 'position_in_squad': i}
            for i in range(2, 16)
        ]

        ideal_result = service._calculate_structure_balance(ideal_squad, 0, 100)
        few_result = service._calculate_structure_balance(few_squad, 0, 100)

        assert ideal_result.premium_score > few_result.premium_score
        assert ideal_result.num_premiums == 3
        assert few_result.num_premiums == 1


# =============================================================================
# RISK PROFILE TESTS
# =============================================================================

class TestRiskProfile:
    """Tests for risk profile component"""

    def test_injury_risk_penalty(self, service_with_mocks):
        """Injured/doubtful players should reduce score"""
        service, _, _ = service_with_mocks

        # Healthy squad
        healthy_squad = [
            {'status': 'a', 'chance_of_playing': None, 'position_in_squad': i,
             'team_id': i, 'name': f'Player{i}', 'ownership': 20.0, 'minutes': 810, 'games_played': 9}
            for i in range(1, 12)
        ]

        # Squad with injuries
        injured_squad = [
            {'status': 'a', 'chance_of_playing': None, 'position_in_squad': 1,
             'team_id': 1, 'name': 'Healthy1', 'ownership': 20.0, 'minutes': 810, 'games_played': 9},
            {'status': 'i', 'chance_of_playing': 0, 'position_in_squad': 2,
             'team_id': 2, 'name': 'Injured1', 'ownership': 20.0, 'minutes': 180, 'games_played': 2},
            {'status': 'd', 'chance_of_playing': 25, 'position_in_squad': 3,
             'team_id': 3, 'name': 'Doubtful1', 'ownership': 20.0, 'minutes': 450, 'games_played': 5},
        ] + [
            {'status': 'a', 'chance_of_playing': None, 'position_in_squad': i,
             'team_id': i, 'name': f'Player{i}', 'ownership': 20.0, 'minutes': 810, 'games_played': 9}
            for i in range(4, 12)
        ]

        healthy_result = service._calculate_risk_profile(healthy_squad)
        injured_result = service._calculate_risk_profile(injured_squad)

        assert healthy_result.score > injured_result.score
        assert injured_result.injury_risk_count == 2
        assert len(injured_result.flags) > 0

    def test_club_stacking_penalty(self, service_with_mocks):
        """4+ players from same club should be penalized"""
        service, _, _ = service_with_mocks

        # Diverse squad
        diverse_squad = [
            {'team_id': i, 'team_name': f'Team{i}', 'position_in_squad': i,
             'status': 'a', 'chance_of_playing': None, 'ownership': 20.0,
             'minutes': 810, 'games_played': 9, 'name': f'Player{i}'}
            for i in range(1, 12)
        ]

        # Stacked squad (5 from team 1)
        stacked_squad = [
            {'team_id': 1, 'team_name': 'Arsenal', 'position_in_squad': i,
             'status': 'a', 'chance_of_playing': None, 'ownership': 20.0,
             'minutes': 810, 'games_played': 9, 'name': f'Arsenal{i}'}
            for i in range(1, 6)
        ] + [
            {'team_id': i, 'team_name': f'Team{i}', 'position_in_squad': i,
             'status': 'a', 'chance_of_playing': None, 'ownership': 20.0,
             'minutes': 810, 'games_played': 9, 'name': f'Player{i}'}
            for i in range(6, 12)
        ]

        diverse_result = service._calculate_risk_profile(diverse_squad)
        stacked_result = service._calculate_risk_profile(stacked_squad)

        assert diverse_result.score > stacked_result.score
        assert stacked_result.max_club_stack == 5

    def test_differential_overload(self, service_with_mocks):
        """Too many low-owned differentials should increase risk"""
        service, _, _ = service_with_mocks

        # Template squad (high ownership)
        template_squad = [
            {'ownership': 40.0, 'position_in_squad': i, 'team_id': i,
             'status': 'a', 'chance_of_playing': None, 'minutes': 810,
             'games_played': 9, 'name': f'Template{i}'}
            for i in range(1, 12)
        ]

        # Differential squad (6+ players <10% owned)
        diff_squad = [
            {'ownership': 5.0, 'position_in_squad': i, 'team_id': i,
             'status': 'a', 'chance_of_playing': None, 'minutes': 810,
             'games_played': 9, 'name': f'Diff{i}'}
            for i in range(1, 7)  # 6 differentials
        ] + [
            {'ownership': 40.0, 'position_in_squad': i, 'team_id': i,
             'status': 'a', 'chance_of_playing': None, 'minutes': 810,
             'games_played': 9, 'name': f'Template{i}'}
            for i in range(7, 12)
        ]

        template_result = service._calculate_risk_profile(template_squad)
        diff_result = service._calculate_risk_profile(diff_squad)

        assert template_result.score >= diff_result.score
        assert diff_result.differential_count == 6


# =============================================================================
# OPTIONALITY TESTS
# =============================================================================

class TestOptionality:
    """Tests for optionality & flexibility component"""

    def test_free_transfers_scoring(self, service_with_mocks, mock_bootstrap):
        """More free transfers should score higher"""
        service, _, _ = service_with_mocks

        squad = [{'id': i, 'position': 'MID', 'price': 7.0, 'position_in_squad': i}
                 for i in range(1, 16)]

        result_2ft = service._calculate_optionality(squad, 1.0, 2, [], None, mock_bootstrap)
        result_1ft = service._calculate_optionality(squad, 1.0, 1, [], None, mock_bootstrap)
        result_0ft = service._calculate_optionality(squad, 1.0, 0, [], None, mock_bootstrap)

        assert result_2ft.ft_score > result_1ft.ft_score > result_0ft.ft_score

    def test_bank_balance_scoring(self, service_with_mocks, mock_bootstrap):
        """Higher bank should enable more flexibility"""
        service, _, _ = service_with_mocks

        squad = [{'id': i, 'position': 'MID', 'price': 7.0, 'position_in_squad': i}
                 for i in range(1, 16)]

        result_high = service._calculate_optionality(squad, 2.5, 1, [], None, mock_bootstrap)
        result_med = service._calculate_optionality(squad, 1.0, 1, [], None, mock_bootstrap)
        result_low = service._calculate_optionality(squad, 0.0, 1, [], None, mock_bootstrap)

        assert result_high.bank_score > result_med.bank_score > result_low.bank_score

    def test_wildcard_active(self, service_with_mocks, mock_bootstrap):
        """Wildcard active should maximize optionality"""
        service, _, _ = service_with_mocks

        squad = [{'id': i, 'position': 'MID', 'price': 7.0, 'position_in_squad': i}
                 for i in range(1, 16)]

        result = service._calculate_optionality(squad, 0.0, 0, [], 'wildcard', mock_bootstrap)

        assert result.score == 100
        assert 'Wildcard active' in result.note

    def test_chip_availability(self, service_with_mocks, mock_bootstrap, mock_chips_available, mock_chips_some_used):
        """More available chips should score higher"""
        service, _, _ = service_with_mocks

        squad = [{'id': i, 'position': 'MID', 'price': 7.0, 'position_in_squad': i}
                 for i in range(1, 16)]

        result_all = service._calculate_optionality(squad, 1.0, 1, mock_chips_available, None, mock_bootstrap)
        result_some = service._calculate_optionality(squad, 1.0, 1, mock_chips_some_used, None, mock_bootstrap)

        assert result_all.chip_score > result_some.chip_score
        assert len(result_all.available_chips) > len(result_some.available_chips)


# =============================================================================
# INTEGRATION TESTS
# =============================================================================

class TestFullScoreCalculation:
    """Integration tests for complete score calculation"""

    def test_compute_full_score_with_team_id(self, service_with_mocks, mock_strong_team_picks):
        """Full score calculation should return valid FanapTeamScore"""
        service, mock_client, _ = service_with_mocks

        mock_client.get_team_picks.return_value = mock_strong_team_picks
        mock_client.get_free_transfers.return_value = {'free_transfers': 2}
        mock_client.get_team_history.return_value = {'chips': []}

        result = service.compute_fanap_team_score(team_id=12345, horizon_gws=5)

        assert 0 <= result.score <= 100
        assert result.grade in ['A+', 'A', 'B+', 'B', 'C+', 'C', 'D', 'F']
        assert len(result.insights) <= 5
        assert result.team_id == 12345
        assert result.horizon_gws == 5

    def test_compute_score_with_team_data(self, service_with_mocks, mock_strong_team_picks, mock_bootstrap):
        """Should work with manually provided team_data"""
        service, mock_client, _ = service_with_mocks

        # Don't set get_team_picks - we're providing data directly
        team_data = mock_strong_team_picks.copy()
        team_data['free_transfers'] = 2
        team_data['chips'] = []

        result = service.compute_fanap_team_score(team_data=team_data, horizon_gws=5)

        assert 0 <= result.score <= 100
        assert result.team_id is None  # No team_id when using team_data

    def test_score_deterministic(self, service_with_mocks, mock_strong_team_picks):
        """Same input should produce same score"""
        service, mock_client, _ = service_with_mocks

        mock_client.get_team_picks.return_value = mock_strong_team_picks
        mock_client.get_free_transfers.return_value = {'free_transfers': 2}
        mock_client.get_team_history.return_value = {'chips': []}

        result1 = service.compute_fanap_team_score(team_id=12345, horizon_gws=5)
        result2 = service.compute_fanap_team_score(team_id=12345, horizon_gws=5)

        assert result1.score == result2.score
        assert result1.grade == result2.grade

    def test_strong_team_scores_higher(self, service_with_mocks, mock_strong_team_picks, mock_weak_team_picks):
        """Strong template team should score higher than weak team"""
        service, mock_client, _ = service_with_mocks

        mock_client.get_free_transfers.return_value = {'free_transfers': 1}
        mock_client.get_team_history.return_value = {'chips': []}

        mock_client.get_team_picks.return_value = mock_strong_team_picks
        strong_result = service.compute_fanap_team_score(team_id=11111)

        mock_client.get_team_picks.return_value = mock_weak_team_picks
        weak_result = service.compute_fanap_team_score(team_id=22222)

        assert strong_result.score > weak_result.score

    def test_horizon_affects_expected_points(self, service_with_mocks, mock_strong_team_picks):
        """Longer horizon should show more expected points"""
        service, mock_client, _ = service_with_mocks

        mock_client.get_team_picks.return_value = mock_strong_team_picks
        mock_client.get_free_transfers.return_value = {'free_transfers': 1}
        mock_client.get_team_history.return_value = {'chips': []}

        result_3gw = service.compute_fanap_team_score(team_id=12345, horizon_gws=3)
        result_8gw = service.compute_fanap_team_score(team_id=12345, horizon_gws=8)

        assert result_8gw.squad_strength.total_xp > result_3gw.squad_strength.total_xp


# =============================================================================
# EDGE CASE TESTS
# =============================================================================

class TestEdgeCases:
    """Tests for edge cases and error handling"""

    def test_missing_team_id_and_data(self, service_with_mocks):
        """Should raise error when neither team_id nor team_data provided"""
        service, _, _ = service_with_mocks

        with pytest.raises(ValueError, match="Must provide either team_id or team_data"):
            service.compute_fanap_team_score()

    def test_team_not_found(self, service_with_mocks):
        """Should raise error when team data cannot be fetched"""
        service, mock_client, _ = service_with_mocks

        mock_client.get_team_picks.return_value = None

        with pytest.raises(ValueError, match="Could not fetch squad data"):
            service.compute_fanap_team_score(team_id=99999)

    def test_horizon_clamping(self, service_with_mocks, mock_strong_team_picks):
        """Horizon should be clamped to 3-8 range"""
        service, mock_client, _ = service_with_mocks

        mock_client.get_team_picks.return_value = mock_strong_team_picks
        mock_client.get_free_transfers.return_value = {'free_transfers': 1}
        mock_client.get_team_history.return_value = {'chips': []}

        result_low = service.compute_fanap_team_score(team_id=12345, horizon_gws=1)
        result_high = service.compute_fanap_team_score(team_id=12345, horizon_gws=20)

        assert result_low.horizon_gws == 3  # Clamped to minimum
        assert result_high.horizon_gws == 8  # Clamped to maximum

    def test_empty_fixtures(self, service_with_mocks, mock_strong_team_picks, mock_bootstrap):
        """Should handle empty fixtures gracefully"""
        service, mock_client, mock_fpl_service = service_with_mocks

        mock_client.get_team_picks.return_value = mock_strong_team_picks
        mock_client.get_free_transfers.return_value = {'free_transfers': 1}
        mock_client.get_team_history.return_value = {'chips': []}
        mock_fpl_service.get_fixture_difficulty_matrix.return_value = {'teams': []}

        # Should not raise, should use fallback estimates
        result = service.compute_fanap_team_score(team_id=12345)
        assert result.score >= 0

    def test_free_hit_active(self, service_with_mocks, mock_strong_team_picks, mock_bootstrap):
        """Free Hit should maximize optionality"""
        service, mock_client, _ = service_with_mocks

        picks = mock_strong_team_picks.copy()
        picks['active_chip'] = 'freehit'

        mock_client.get_team_picks.return_value = picks
        mock_client.get_free_transfers.return_value = {'free_transfers': 0}
        mock_client.get_team_history.return_value = {'chips': []}

        result = service.compute_fanap_team_score(team_id=12345)

        assert result.optionality.score == 100
        assert 'Free Hit active' in result.optionality.note


# =============================================================================
# INSIGHTS TESTS
# =============================================================================

class TestInsightsGeneration:
    """Tests for insights generation"""

    def test_insights_limit(self, service_with_mocks, mock_strong_team_picks):
        """Should return at most 5 insights"""
        service, mock_client, _ = service_with_mocks

        mock_client.get_team_picks.return_value = mock_strong_team_picks
        mock_client.get_free_transfers.return_value = {'free_transfers': 1}
        mock_client.get_team_history.return_value = {'chips': []}

        result = service.compute_fanap_team_score(team_id=12345)

        assert len(result.insights) <= 5

    def test_insights_have_required_fields(self, service_with_mocks, mock_strong_team_picks):
        """Each insight should have category, severity, and message"""
        service, mock_client, _ = service_with_mocks

        mock_client.get_team_picks.return_value = mock_strong_team_picks
        mock_client.get_free_transfers.return_value = {'free_transfers': 1}
        mock_client.get_team_history.return_value = {'chips': []}

        result = service.compute_fanap_team_score(team_id=12345)

        for insight in result.insights:
            assert insight.category in ['squad_strength', 'structure', 'risk', 'optionality']
            assert insight.severity is not None
            assert insight.message


# =============================================================================
# HELPER FUNCTION TESTS
# =============================================================================

class TestHelperFunctions:
    """Tests for helper functions"""

    def test_score_to_grade(self, service_with_mocks):
        """Grade conversion should be correct"""
        service, _, _ = service_with_mocks

        assert service._score_to_grade(95) == 'A+'
        assert service._score_to_grade(85) == 'A'
        assert service._score_to_grade(77) == 'B+'
        assert service._score_to_grade(72) == 'B'
        assert service._score_to_grade(66) == 'C+'
        assert service._score_to_grade(62) == 'C'
        assert service._score_to_grade(55) == 'D'
        assert service._score_to_grade(40) == 'F'

    def test_get_template_players(self, service_with_mocks, mock_bootstrap):
        """Should return top owned players"""
        service, _, _ = service_with_mocks

        templates = service._get_template_players(mock_bootstrap, top_n=5)

        assert len(templates) == 5
        # Should be sorted by ownership
        assert float(templates[0].get('selected_by_percent', 0)) >= \
               float(templates[1].get('selected_by_percent', 0))


# =============================================================================
# SINGLETON TESTS
# =============================================================================

class TestSingleton:
    """Tests for singleton accessor"""

    def test_get_team_scoring_service(self):
        """Singleton should return same instance"""
        with patch('services.team_scoring.FPLAPIClient'), \
             patch('services.team_scoring.get_fpl_service'):
            from services.team_scoring import get_team_scoring_service

            # Reset singleton for test
            import services.team_scoring
            services.team_scoring._team_scoring_service = None

            service1 = get_team_scoring_service()
            service2 = get_team_scoring_service()

            assert service1 is service2
