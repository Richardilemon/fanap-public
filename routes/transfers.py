"""
Transfer Market routes - player analysis and transfer suggestions
"""
from flask import Blueprint, render_template, request
from services.fpl_data import get_fpl_service
import time

transfers_bp = Blueprint('transfers', __name__)

# Simple in-memory cache
_cache = {}
_cache_time = {}
CACHE_TTL = 300  # 5 minutes


def cached_data(key, fetch_func):
    """Simple cache wrapper with TTL"""
    now = time.time()
    if key in _cache and now - _cache_time.get(key, 0) < CACHE_TTL:
        return _cache[key]

    start = time.time()
    data = fetch_func()
    elapsed = time.time() - start
    print(f"[PERF] {key}: {elapsed:.2f}s")

    _cache[key] = data
    _cache_time[key] = now
    return data


@transfers_bp.route('/transfers')
def transfers():
    """Transfer Market page - player values, form, and transfer targets"""
    service = get_fpl_service()

    # Get filter
    position_filter = request.args.get('pos', 'all')

    # Get current gameweek
    current_gw = cached_data('current_gw', lambda: service.get_current_gameweek())

    # Get top points players (our "smart targets")
    top_players = cached_data('top_players_30', lambda: service.get_top_points(30))

    # Get hidden gems for differentials
    differentials = cached_data('differentials', lambda: service.get_hidden_gems(max_ownership=10.0, limit=10))

    # Get FDR matrix for fixtures
    fdr_matrix = cached_data('fdr_matrix_3', lambda: service.get_fixture_difficulty_matrix(3))

    # Build team fixtures map
    team_fixtures_map = {}
    for team_data in fdr_matrix.get('teams', []):
        team_fixtures_map[team_data.get('name', '')] = team_data.get('fixtures', [])[:3]

    # Add fixtures to top players
    for player in top_players:
        team_name = player.get('team', '')
        player['fixtures'] = team_fixtures_map.get(team_name, [])
        # Calculate a simple "form" score based on points per game
        games = player.get('games', 1)
        if games > 0:
            player['form'] = round(player['total_points'] / games, 1)
        else:
            player['form'] = 0

    # Add fixtures to differentials
    for diff in differentials:
        team_name = diff.get('team', '')
        diff['fixtures'] = team_fixtures_map.get(team_name, [])

    # Mock data for price changes (would need live API integration)
    price_risers = [
        {'name': 'B. Saka', 'team': 'ARS', 'position': 'MID', 'change_pct': 100.2},
        {'name': 'P. Foden', 'team': 'MCI', 'position': 'MID', 'change_pct': 98.5},
    ]

    price_fallers = [
        {'name': 'Son Heung-min', 'team': 'TOT', 'position': 'MID', 'change_pct': -102.0},
        {'name': 'K. Mitoma', 'team': 'BHA', 'position': 'MID', 'change_pct': -95.0},
    ]

    return render_template(
        'transfer_market.html',
        gameweek=current_gw,
        top_players=top_players[:15],
        differentials=differentials[:5],
        price_risers=price_risers,
        price_fallers=price_fallers,
        position_filter=position_filter,
        active_page='transfers'
    )
