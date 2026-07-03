"""
Pytest fixtures for Fanap Team Scoring tests
"""
import pytest
from unittest.mock import Mock, patch, MagicMock
import os
import sys

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Let tests import flask_app without a persisted secret key — an ephemeral
# one is generated per run (see flask_app.py).
os.environ.setdefault('FLASK_DEV_SECRET_KEY', '1')


@pytest.fixture(autouse=True)
def mock_env_vars(monkeypatch):
    """Set required environment variables for tests"""
    monkeypatch.setenv('DATABASE_URL', 'postgresql://test:test@localhost/test')


@pytest.fixture
def mock_bootstrap():
    """Mock FPL bootstrap-static data"""
    return {
        'elements': [
            # Premium forward - Haaland
            {'id': 1, 'web_name': 'Haaland', 'team': 11, 'element_type': 4,
             'now_cost': 145, 'form': '8.5', 'total_points': 150,
             'selected_by_percent': '65.0', 'status': 'a', 'minutes': 810,
             'starts': 10, 'chance_of_playing_next_round': None},
            # Premium mid - Salah
            {'id': 2, 'web_name': 'Salah', 'team': 10, 'element_type': 3,
             'now_cost': 130, 'form': '7.0', 'total_points': 120,
             'selected_by_percent': '45.0', 'status': 'a', 'minutes': 900,
             'starts': 10, 'chance_of_playing_next_round': None},
            # Premium mid - Palmer
            {'id': 3, 'web_name': 'Palmer', 'team': 4, 'element_type': 3,
             'now_cost': 110, 'form': '6.5', 'total_points': 100,
             'selected_by_percent': '55.0', 'status': 'a', 'minutes': 850,
             'starts': 10, 'chance_of_playing_next_round': None},
            # Mid-price defender
            {'id': 4, 'web_name': 'Alexander-Arnold', 'team': 10, 'element_type': 2,
             'now_cost': 75, 'form': '5.5', 'total_points': 80,
             'selected_by_percent': '30.0', 'status': 'a', 'minutes': 720,
             'starts': 8, 'chance_of_playing_next_round': None},
            # Budget defender
            {'id': 5, 'web_name': 'Murillo', 'team': 14, 'element_type': 2,
             'now_cost': 45, 'form': '4.0', 'total_points': 50,
             'selected_by_percent': '20.0', 'status': 'a', 'minutes': 810,
             'starts': 9, 'chance_of_playing_next_round': None},
            # Budget defender
            {'id': 6, 'web_name': 'Gabriel', 'team': 1, 'element_type': 2,
             'now_cost': 60, 'form': '4.5', 'total_points': 65,
             'selected_by_percent': '25.0', 'status': 'a', 'minutes': 900,
             'starts': 10, 'chance_of_playing_next_round': None},
            # Budget defender
            {'id': 7, 'web_name': 'Lewis', 'team': 11, 'element_type': 2,
             'now_cost': 42, 'form': '3.0', 'total_points': 35,
             'selected_by_percent': '8.0', 'status': 'a', 'minutes': 450,
             'starts': 5, 'chance_of_playing_next_round': None},
            # Budget mid
            {'id': 8, 'web_name': 'Mbeumo', 'team': 3, 'element_type': 3,
             'now_cost': 75, 'form': '5.0', 'total_points': 70,
             'selected_by_percent': '15.0', 'status': 'a', 'minutes': 810,
             'starts': 9, 'chance_of_playing_next_round': None},
            # Budget mid
            {'id': 9, 'web_name': 'Rogers', 'team': 2, 'element_type': 3,
             'now_cost': 55, 'form': '4.5', 'total_points': 55,
             'selected_by_percent': '10.0', 'status': 'a', 'minutes': 720,
             'starts': 8, 'chance_of_playing_next_round': None},
            # Budget forward
            {'id': 10, 'web_name': 'Welbeck', 'team': 3, 'element_type': 4,
             'now_cost': 58, 'form': '4.0', 'total_points': 45,
             'selected_by_percent': '12.0', 'status': 'a', 'minutes': 630,
             'starts': 7, 'chance_of_playing_next_round': None},
            # Keeper 1
            {'id': 11, 'web_name': 'Raya', 'team': 1, 'element_type': 1,
             'now_cost': 55, 'form': '5.0', 'total_points': 60,
             'selected_by_percent': '18.0', 'status': 'a', 'minutes': 900,
             'starts': 10, 'chance_of_playing_next_round': None},
            # Bench keeper
            {'id': 12, 'web_name': 'Flekken', 'team': 3, 'element_type': 1,
             'now_cost': 40, 'form': '3.0', 'total_points': 35,
             'selected_by_percent': '5.0', 'status': 'a', 'minutes': 900,
             'starts': 10, 'chance_of_playing_next_round': None},
            # Bench defender
            {'id': 13, 'web_name': 'Mykolenko', 'team': 7, 'element_type': 2,
             'now_cost': 40, 'form': '2.5', 'total_points': 25,
             'selected_by_percent': '3.0', 'status': 'a', 'minutes': 540,
             'starts': 6, 'chance_of_playing_next_round': None},
            # Bench mid (cheap fodder)
            {'id': 14, 'web_name': 'Andreas', 'team': 8, 'element_type': 3,
             'now_cost': 45, 'form': '2.0', 'total_points': 20,
             'selected_by_percent': '2.0', 'status': 'a', 'minutes': 360,
             'starts': 4, 'chance_of_playing_next_round': None},
            # Bench forward (cheap fodder)
            {'id': 15, 'web_name': 'Delap', 'team': 9, 'element_type': 4,
             'now_cost': 55, 'form': '3.5', 'total_points': 40,
             'selected_by_percent': '8.0', 'status': 'a', 'minutes': 720,
             'starts': 8, 'chance_of_playing_next_round': None},
            # Injured player for tests
            {'id': 16, 'web_name': 'InjuredPlayer', 'team': 1, 'element_type': 3,
             'now_cost': 80, 'form': '0.0', 'total_points': 30,
             'selected_by_percent': '5.0', 'status': 'i', 'minutes': 180,
             'starts': 2, 'chance_of_playing_next_round': 0},
            # Doubtful player
            {'id': 17, 'web_name': 'DoubtfulPlayer', 'team': 2, 'element_type': 2,
             'now_cost': 50, 'form': '3.0', 'total_points': 35,
             'selected_by_percent': '4.0', 'status': 'd', 'minutes': 450,
             'starts': 5, 'chance_of_playing_next_round': 25},
        ],
        'teams': [
            {'id': 1, 'short_name': 'ARS', 'name': 'Arsenal',
             'strength_attack_home': 1300, 'strength_defence_home': 1250},
            {'id': 2, 'short_name': 'AVL', 'name': 'Aston Villa',
             'strength_attack_home': 1150, 'strength_defence_home': 1100},
            {'id': 3, 'short_name': 'BRE', 'name': 'Brentford',
             'strength_attack_home': 1100, 'strength_defence_home': 1050},
            {'id': 4, 'short_name': 'CHE', 'name': 'Chelsea',
             'strength_attack_home': 1200, 'strength_defence_home': 1150},
            {'id': 7, 'short_name': 'EVE', 'name': 'Everton',
             'strength_attack_home': 1000, 'strength_defence_home': 1050},
            {'id': 8, 'short_name': 'FUL', 'name': 'Fulham',
             'strength_attack_home': 1050, 'strength_defence_home': 1000},
            {'id': 9, 'short_name': 'IPS', 'name': 'Ipswich',
             'strength_attack_home': 950, 'strength_defence_home': 900},
            {'id': 10, 'short_name': 'LIV', 'name': 'Liverpool',
             'strength_attack_home': 1350, 'strength_defence_home': 1280},
            {'id': 11, 'short_name': 'MCI', 'name': 'Man City',
             'strength_attack_home': 1400, 'strength_defence_home': 1300},
            {'id': 14, 'short_name': 'NFO', 'name': 'Nottingham Forest',
             'strength_attack_home': 1050, 'strength_defence_home': 1100},
        ],
        'element_types': [
            {'id': 1, 'singular_name_short': 'GKP'},
            {'id': 2, 'singular_name_short': 'DEF'},
            {'id': 3, 'singular_name_short': 'MID'},
            {'id': 4, 'singular_name_short': 'FWD'},
        ],
        'events': [
            {'id': 19, 'is_current': False, 'finished': True},
            {'id': 20, 'is_current': True, 'finished': False, 'is_next': False},
            {'id': 21, 'is_current': False, 'finished': False, 'is_next': True},
        ]
    }


@pytest.fixture
def mock_strong_team_picks():
    """Mock picks for a strong template team"""
    return {
        'picks': [
            # Starting XI
            {'element': 11, 'position': 1, 'is_captain': False, 'is_vice_captain': False, 'multiplier': 1},  # Raya
            {'element': 4, 'position': 2, 'is_captain': False, 'is_vice_captain': False, 'multiplier': 1},   # TAA
            {'element': 5, 'position': 3, 'is_captain': False, 'is_vice_captain': False, 'multiplier': 1},   # Murillo
            {'element': 6, 'position': 4, 'is_captain': False, 'is_vice_captain': False, 'multiplier': 1},   # Gabriel
            {'element': 7, 'position': 5, 'is_captain': False, 'is_vice_captain': False, 'multiplier': 1},   # Lewis
            {'element': 2, 'position': 6, 'is_captain': False, 'is_vice_captain': True, 'multiplier': 1},    # Salah
            {'element': 3, 'position': 7, 'is_captain': False, 'is_vice_captain': False, 'multiplier': 1},   # Palmer
            {'element': 8, 'position': 8, 'is_captain': False, 'is_vice_captain': False, 'multiplier': 1},   # Mbeumo
            {'element': 9, 'position': 9, 'is_captain': False, 'is_vice_captain': False, 'multiplier': 1},   # Rogers
            {'element': 1, 'position': 10, 'is_captain': True, 'is_vice_captain': False, 'multiplier': 2},   # Haaland (C)
            {'element': 10, 'position': 11, 'is_captain': False, 'is_vice_captain': False, 'multiplier': 1}, # Welbeck
            # Bench
            {'element': 12, 'position': 12, 'is_captain': False, 'is_vice_captain': False, 'multiplier': 1}, # Flekken
            {'element': 13, 'position': 13, 'is_captain': False, 'is_vice_captain': False, 'multiplier': 1}, # Mykolenko
            {'element': 14, 'position': 14, 'is_captain': False, 'is_vice_captain': False, 'multiplier': 1}, # Andreas
            {'element': 15, 'position': 15, 'is_captain': False, 'is_vice_captain': False, 'multiplier': 1}, # Delap
        ],
        'entry_history': {
            'bank': 15,  # 1.5m
            'value': 1030,  # 103.0m
            'event_transfers': 0,
            'points': 55,
            'rank': 150000
        },
        'active_chip': None
    }


@pytest.fixture
def mock_weak_team_picks():
    """Mock picks for a weak unbalanced team"""
    return {
        'picks': [
            # Starting XI - includes injured and doubtful players
            {'element': 11, 'position': 1, 'is_captain': False, 'is_vice_captain': False, 'multiplier': 1},  # Raya
            {'element': 4, 'position': 2, 'is_captain': False, 'is_vice_captain': False, 'multiplier': 1},   # TAA
            {'element': 17, 'position': 3, 'is_captain': False, 'is_vice_captain': False, 'multiplier': 1},  # Doubtful
            {'element': 13, 'position': 4, 'is_captain': False, 'is_vice_captain': False, 'multiplier': 1},  # Mykolenko
            {'element': 7, 'position': 5, 'is_captain': False, 'is_vice_captain': False, 'multiplier': 1},   # Lewis
            {'element': 16, 'position': 6, 'is_captain': False, 'is_vice_captain': False, 'multiplier': 1},  # Injured
            {'element': 14, 'position': 7, 'is_captain': False, 'is_vice_captain': False, 'multiplier': 1},  # Andreas
            {'element': 9, 'position': 8, 'is_captain': False, 'is_vice_captain': False, 'multiplier': 1},   # Rogers
            {'element': 8, 'position': 9, 'is_captain': False, 'is_vice_captain': False, 'multiplier': 1},   # Mbeumo
            {'element': 1, 'position': 10, 'is_captain': True, 'is_vice_captain': False, 'multiplier': 2},   # Haaland
            {'element': 10, 'position': 11, 'is_captain': False, 'is_vice_captain': True, 'multiplier': 1},  # Welbeck
            # Weak bench
            {'element': 12, 'position': 12, 'is_captain': False, 'is_vice_captain': False, 'multiplier': 1}, # Flekken
            {'element': 5, 'position': 13, 'is_captain': False, 'is_vice_captain': False, 'multiplier': 1},  # Murillo
            {'element': 6, 'position': 14, 'is_captain': False, 'is_vice_captain': False, 'multiplier': 1},  # Gabriel
            {'element': 15, 'position': 15, 'is_captain': False, 'is_vice_captain': False, 'multiplier': 1}, # Delap
        ],
        'entry_history': {
            'bank': 30,  # 3.0m in bank (too much)
            'value': 980,  # 98.0m
            'event_transfers': 1,
            'points': 35,
            'rank': 2500000
        },
        'active_chip': None
    }


@pytest.fixture
def mock_fixtures_matrix():
    """Mock fixture difficulty matrix"""
    return {
        'teams': [
            {'team_id': 1, 'short_name': 'ARS', 'fixtures': [
                {'gameweek': 21, 'opponent': 'BOU', 'difficulty': 2, 'venue': 'H'},
                {'gameweek': 22, 'opponent': 'WHU', 'difficulty': 2, 'venue': 'A'},
                {'gameweek': 23, 'opponent': 'MCI', 'difficulty': 5, 'venue': 'H'},
                {'gameweek': 24, 'opponent': 'NFO', 'difficulty': 2, 'venue': 'A'},
                {'gameweek': 25, 'opponent': 'EVE', 'difficulty': 2, 'venue': 'H'},
            ]},
            {'team_id': 3, 'short_name': 'BRE', 'fixtures': [
                {'gameweek': 21, 'opponent': 'LIV', 'difficulty': 4, 'venue': 'A'},
                {'gameweek': 22, 'opponent': 'ARS', 'difficulty': 4, 'venue': 'H'},
                {'gameweek': 23, 'opponent': 'IPS', 'difficulty': 2, 'venue': 'A'},
                {'gameweek': 24, 'opponent': 'MCI', 'difficulty': 5, 'venue': 'H'},
                {'gameweek': 25, 'opponent': 'NFO', 'difficulty': 2, 'venue': 'A'},
            ]},
            {'team_id': 4, 'short_name': 'CHE', 'fixtures': [
                {'gameweek': 21, 'opponent': 'IPS', 'difficulty': 2, 'venue': 'H'},
                {'gameweek': 22, 'opponent': 'NFO', 'difficulty': 2, 'venue': 'A'},
                {'gameweek': 23, 'opponent': 'WHU', 'difficulty': 3, 'venue': 'H'},
                {'gameweek': 24, 'opponent': 'BOU', 'difficulty': 2, 'venue': 'A'},
                {'gameweek': 25, 'opponent': 'AVL', 'difficulty': 3, 'venue': 'H'},
            ]},
            {'team_id': 10, 'short_name': 'LIV', 'fixtures': [
                {'gameweek': 21, 'opponent': 'BRE', 'difficulty': 3, 'venue': 'H'},
                {'gameweek': 22, 'opponent': 'LUT', 'difficulty': 2, 'venue': 'A'},
                {'gameweek': 23, 'opponent': 'ARS', 'difficulty': 4, 'venue': 'A'},
                {'gameweek': 24, 'opponent': 'EVE', 'difficulty': 3, 'venue': 'H'},
                {'gameweek': 25, 'opponent': 'MCI', 'difficulty': 5, 'venue': 'A'},
            ]},
            {'team_id': 11, 'short_name': 'MCI', 'fixtures': [
                {'gameweek': 21, 'opponent': 'EVE', 'difficulty': 2, 'venue': 'H'},
                {'gameweek': 22, 'opponent': 'BOU', 'difficulty': 2, 'venue': 'A'},
                {'gameweek': 23, 'opponent': 'ARS', 'difficulty': 4, 'venue': 'A'},
                {'gameweek': 24, 'opponent': 'BRE', 'difficulty': 2, 'venue': 'A'},
                {'gameweek': 25, 'opponent': 'LIV', 'difficulty': 4, 'venue': 'H'},
            ]},
            {'team_id': 14, 'short_name': 'NFO', 'fixtures': [
                {'gameweek': 21, 'opponent': 'WHU', 'difficulty': 3, 'venue': 'H'},
                {'gameweek': 22, 'opponent': 'CHE', 'difficulty': 4, 'venue': 'H'},
                {'gameweek': 23, 'opponent': 'EVE', 'difficulty': 2, 'venue': 'A'},
                {'gameweek': 24, 'opponent': 'ARS', 'difficulty': 5, 'venue': 'H'},
                {'gameweek': 25, 'opponent': 'BRE', 'difficulty': 3, 'venue': 'H'},
            ]},
        ],
        'gameweeks': [21, 22, 23, 24, 25]
    }


@pytest.fixture
def mock_xgi_data():
    """Mock xG/xA data for players"""
    return {
        'Haaland': {'avg_xg': 0.85, 'avg_xa': 0.15, 'avg_minutes': 88, 'games': 5},
        'Salah': {'avg_xg': 0.55, 'avg_xa': 0.35, 'avg_minutes': 90, 'games': 5},
        'Palmer': {'avg_xg': 0.45, 'avg_xa': 0.40, 'avg_minutes': 85, 'games': 5},
        'Alexander-Arnold': {'avg_xg': 0.05, 'avg_xa': 0.25, 'avg_minutes': 80, 'games': 4},
        'Mbeumo': {'avg_xg': 0.35, 'avg_xa': 0.20, 'avg_minutes': 85, 'games': 5},
    }


@pytest.fixture
def mock_chips_available():
    """Mock chips data - all available"""
    return [
        {'name': 'wildcard', 'event': None, 'available': True},
        {'name': 'freehit', 'event': None, 'available': True},
        {'name': 'bboost', 'event': None, 'available': True},
        {'name': '3xc', 'event': None, 'available': True},
    ]


@pytest.fixture
def mock_chips_some_used():
    """Mock chips data - some used"""
    return [
        {'name': 'wildcard', 'event': 5, 'available': False},
        {'name': 'freehit', 'event': None, 'available': True},
        {'name': 'bboost', 'event': 10, 'available': False},
        {'name': '3xc', 'event': None, 'available': True},
    ]


@pytest.fixture
def mock_free_transfers():
    """Mock free transfers response"""
    return {
        'free_transfers': 2,
        'remaining_transfers': 2,
        'transfers_made_this_gw': 0,
        'status': 'ok',
        'banked': True,
        'points_hit': 0
    }


@pytest.fixture
def service_with_mocks(mock_bootstrap, mock_fixtures_matrix, mock_xgi_data):
    """
    Create TeamScoringService with all external dependencies mocked.
    """
    with patch('services.team_scoring.FPLAPIClient') as mock_client_class, \
         patch('services.team_scoring.get_fpl_service') as mock_fpl_service:

        # Setup FPLAPIClient mock
        mock_client = MagicMock()
        mock_client.get_bootstrap_static.return_value = mock_bootstrap
        mock_client.get_team_picks.return_value = None
        mock_client.get_free_transfers.return_value = {'free_transfers': 1}
        mock_client.get_team_history.return_value = {'chips': []}
        mock_client_class.return_value = mock_client

        # Setup FPLDataService mock
        mock_service = MagicMock()
        mock_service.get_fixture_difficulty_matrix.return_value = mock_fixtures_matrix
        mock_service.CURRENT_SEASON = '2025-26'

        def mock_execute_query(query, params):
            if params and len(params) >= 1:
                player_name = params[0]
                if player_name in mock_xgi_data:
                    return [mock_xgi_data[player_name]]
            return [{'avg_xg': 0, 'avg_xa': 0, 'avg_minutes': 0, 'games': 0}]

        mock_service.execute_query.side_effect = mock_execute_query
        mock_fpl_service.return_value = mock_service

        from services.team_scoring import TeamScoringService
        service = TeamScoringService()

        yield service, mock_client, mock_service
