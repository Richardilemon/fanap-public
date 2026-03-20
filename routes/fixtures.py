"""
Fixtures routes
"""
from flask import Blueprint, render_template, request
from services.fpl_data import get_fpl_service
from services.cache import cached

fixtures_bp = Blueprint('fixtures', __name__)


def cached_data(key, fetch_func):
    """Delegate to shared cache module (300s TTL)."""
    return cached(key, fetch_func, ttl=300)


@fixtures_bp.route('/fixtures')
def fixtures():
    """Fixtures page - FDR matrix and upcoming matches"""
    service = get_fpl_service()

    # Cache gameweek and teams (rarely change)
    current_gw = cached_data('current_gw', lambda: service.get_current_gameweek())
    all_teams = cached_data('all_teams', lambda: service.get_all_teams())

    # Get gameweek from query param or use next gameweek
    selected_gw = request.args.get('gw', type=int, default=current_gw + 1)

    # Cache FDR matrix (expensive query, changes rarely)
    fdr_matrix = cached_data('fdr_matrix_5', lambda: service.get_fixture_difficulty_matrix(5))

    # Cache upcoming fixtures per gameweek
    upcoming = cached_data(f'fixtures_gw_{selected_gw}', lambda: service.get_upcoming_fixtures(selected_gw))

    return render_template(
        'fixtures.html',
        gameweek=current_gw,
        selected_gw=selected_gw,
        fdr_matrix=fdr_matrix,
        upcoming_fixtures=upcoming,
        teams=all_teams,
        active_page='fixtures'
    )
