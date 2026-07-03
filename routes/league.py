"""
League Leaders routes
"""
import logging
from flask import Blueprint, render_template, jsonify
from services.fpl_data import get_fpl_service
from services.cache import cached

logger = logging.getLogger(__name__)

league_bp = Blueprint('league', __name__)


def cached_data(key, fetch_func):
    """Delegate to shared cache module (300s TTL)."""
    return cached(key, fetch_func, ttl=300)


@league_bp.route('/league-leaders')
def league_leaders():
    """League Leaders page - top scorers, assisters, points, defense, attack"""
    service = get_fpl_service()

    # Fetch all data in ONE query (optimized)
    data = cached_data('league_leaders_all', lambda: service.get_league_leaders_data())
    league_table = cached_data('pl_league_table', lambda: service.get_league_table())

    top_scorers = data['top_scorers']
    top_assisters = data['top_assisters']
    top_points = data['top_points']
    defense_stats = data['defense_stats']
    attack_stats = data['attack_stats']
    current_gw = data['current_gw']

    # Calculate bar percentages for charts
    if top_scorers:
        max_goals = max(p['total_goals'] for p in top_scorers)
        for player in top_scorers:
            player['bar_pct'] = (player['total_goals'] / max_goals * 100) if max_goals > 0 else 0

    if top_assisters:
        max_assists = max(p['total_assists'] for p in top_assisters)
        for player in top_assisters:
            player['bar_pct'] = (player['total_assists'] / max_assists * 100) if max_assists > 0 else 0

    # Calculate bar percentages for top points
    if top_points:
        max_points = max(p['total_points'] for p in top_points)
        for player in top_points:
            player['bar_pct'] = (player['total_points'] / max_points * 100) if max_points > 0 else 0

    # Calculate bar percentages for defense stats
    if defense_stats:
        max_cs = max(t['clean_sheets'] for t in defense_stats)
        for team in defense_stats:
            team['bar_pct'] = (team['clean_sheets'] / max_cs * 100) if max_cs > 0 else 0

    # Calculate bar percentages for attack stats
    if attack_stats:
        max_goals = max(t['goals_scored'] for t in attack_stats)
        for team in attack_stats:
            team['bar_pct'] = (team['goals_scored'] / max_goals * 100) if max_goals > 0 else 0

    # Best defense percentage for the circular indicator
    best_defense = None
    if defense_stats:
        best_defense = defense_stats[0].copy()
        total_cs = sum(t['clean_sheets'] for t in defense_stats)
        best_defense['percentage'] = int((best_defense['clean_sheets'] / total_cs * 100)) if total_cs > 0 else 0

    # Best attack for circular indicator
    best_attack = None
    if attack_stats:
        best_attack = attack_stats[0].copy()
        total_goals = sum(t['goals_scored'] for t in attack_stats)
        best_attack['percentage'] = int((best_attack['goals_scored'] / total_goals * 100)) if total_goals > 0 else 0

    return render_template(
        'league_leaders.html',
        gameweek=current_gw,
        top_scorers=top_scorers[:3],  # Top 3 for cards
        top_scorers_full=top_scorers,  # Full list for charts
        top_assisters=top_assisters[:3],
        top_assisters_full=top_assisters,
        top_points=top_points[:3],
        top_points_full=top_points[:20],  # Top 20 for full table
        defense_stats=defense_stats[:5],
        defense_stats_full=defense_stats,
        best_defense=best_defense,
        attack_stats=attack_stats[:5],
        attack_stats_full=attack_stats,
        best_attack=best_attack,
        league_table=league_table,
        active_page='league_leaders'
    )


@league_bp.route('/api/live-table')
def api_live_table():
    service = get_fpl_service()
    try:
        data = service.get_live_league_table()
        return jsonify(data)
    except Exception:
        import uuid
        ref = uuid.uuid4().hex[:8]
        logger.exception('live-table error (ref %s)', ref)
        return jsonify({'error': f'Internal error (ref {ref})'}), 500
