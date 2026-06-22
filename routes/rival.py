"""
Rival Mode routes - Head-to-Head analysis for FPL
"""
from flask import Blueprint, render_template, request, redirect, url_for, session, flash, jsonify
from services.fpl_data import get_fpl_service
from services.rival import get_rival_service
import sys
import os
import logging

# Add scripts to path for FPL API client
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from scripts.fpl_api_client import FPLAPIClient
from services.subscription_service import premium_required

logger = logging.getLogger(__name__)

rival_bp = Blueprint('rival', __name__)

# Shared FPL client
_fpl_client = None


def get_fpl_client() -> FPLAPIClient:
    """Get shared FPL client"""
    global _fpl_client
    if _fpl_client is None:
        _fpl_client = FPLAPIClient()
    return _fpl_client


@rival_bp.route('/rival')
@premium_required()
def rival():
    """Rival analysis page - enter opponent ID or select from list"""
    # Check if user has connected their team
    team_id = session.get('fpl_team_id')
    if not team_id:
        flash('Connect your team first to use Rival Mode', 'info')
        return redirect(url_for('my_team.connect'))

    # Get user's leagues for the dropdown
    rival_service = get_rival_service()
    fpl_client = get_fpl_client()

    # Get basic team info
    team_info = fpl_client.get_team_info(team_id)
    user_name = f"{team_info.get('player_first_name', '')} {team_info.get('player_last_name', '')}".strip() if team_info else 'Unknown'
    user_points = team_info.get('summary_overall_points', 0) if team_info else 0
    user_rank = team_info.get('summary_overall_rank', 0) if team_info else 0

    # Get user's mini-league rivals
    rivals = rival_service.get_mini_league_rivals(team_id, range_positions=10)

    # Get cup opponent if any
    cup_opponent = rival_service.get_cup_opponent(team_id)

    # Get user's leagues
    leagues = fpl_client.get_entry_leagues(team_id) or []
    # Filter out global leagues
    mini_leagues = [l for l in leagues if l['name'] not in ['Overall', 'Gameweek 1', 'Second Chance']]

    return render_template(
        'rival.html',
        team_id=team_id,
        user_name=user_name,
        user_points=user_points,
        user_rank=user_rank,
        rivals=rivals,
        cup_opponent=cup_opponent,
        mini_leagues=mini_leagues,
    )


@rival_bp.route('/rival/compare/<int:opponent_id>')
@premium_required()
def compare(opponent_id):
    """Side-by-side comparison with specific opponent"""
    team_id = session.get('fpl_team_id')
    if not team_id:
        flash('Connect your team first to use Rival Mode', 'info')
        return redirect(url_for('my_team.connect'))

    rival_service = get_rival_service()
    fpl_service = get_fpl_service()

    # Get current gameweek — use next GW if current is finished (pending picks)
    current_gw = fpl_service.get_current_gameweek()
    bootstrap = FPLAPIClient().get_bootstrap_static()
    current_event = next((e for e in (bootstrap or {}).get('events', []) if e['id'] == current_gw), None)
    gw_to_use = current_gw + 1 if (current_event and current_event.get('finished', False)) else current_gw

    # Get both squads (user's squad uses JWT for selling prices & bank)
    from services.jwt_store import retrieve as _jwt_retrieve
    jwt_token = _jwt_retrieve(session.get('fpl_jwt_ref'))
    my_squad = rival_service.get_squad_with_details(team_id, gw_to_use, jwt_token=jwt_token, validated_team_id=team_id)
    opponent_squad = rival_service.get_squad_with_details(opponent_id, gw_to_use)

    if not my_squad:
        flash('Could not fetch your team data. Please try again.', 'error')
        return redirect(url_for('rival.rival'))

    if not opponent_squad:
        flash('Could not fetch opponent team data. Please check the Team ID.', 'error')
        return redirect(url_for('rival.rival'))

    # Compare squads
    comparison = rival_service.compare_squads(my_squad, opponent_squad)
    strategy = rival_service.calculate_strategy(comparison)

    # Get H2H transfer suggestions (with auth for affordability)
    h2h_suggestions = rival_service.get_h2h_transfer_suggestions(team_id, opponent_id, gw_to_use, jwt_token=jwt_token)

    # Store rival in session for AI Scout context
    session['rival_team_id'] = opponent_id
    session['rival_team_name'] = opponent_squad['team_name']

    return render_template(
        'rival_compare.html',
        my_squad=my_squad,
        opponent_squad=opponent_squad,
        comparison=comparison,
        strategy=strategy,
        h2h_suggestions=h2h_suggestions,
        current_gw=current_gw,
    )


@rival_bp.route('/rival/compare', methods=['POST'])
@premium_required()
def compare_post():
    """Handle form submission to compare with opponent"""
    opponent_id = request.form.get('opponent_id')
    if not opponent_id:
        flash('Please enter an opponent Team ID', 'error')
        return redirect(url_for('rival.rival'))

    try:
        opponent_id = int(opponent_id)
    except ValueError:
        flash('Invalid Team ID. Please enter a number.', 'error')
        return redirect(url_for('rival.rival'))

    return redirect(url_for('rival.compare', opponent_id=opponent_id))


@rival_bp.route('/api/rival/leagues')
@premium_required()
def api_get_leagues():
    """API: Get user's mini-leagues with standings"""
    team_id = session.get('fpl_team_id')
    if not team_id:
        return jsonify({'error': 'No team connected'}), 401

    fpl_client = get_fpl_client()
    leagues = fpl_client.get_entry_leagues(team_id) or []

    # Filter out global leagues
    mini_leagues = [l for l in leagues if l['name'] not in ['Overall', 'Gameweek 1', 'Second Chance']]

    return jsonify({
        'leagues': mini_leagues,
        'count': len(mini_leagues)
    })


@rival_bp.route('/api/rival/league/<int:league_id>/rivals')
@premium_required()
def api_get_league_rivals(league_id):
    """API: Get rivals from a specific league"""
    team_id = session.get('fpl_team_id')
    if not team_id:
        return jsonify({'error': 'No team connected'}), 401

    rival_service = get_rival_service()
    rivals = rival_service.get_mini_league_rivals(team_id, league_id=league_id, range_positions=10)

    return jsonify({
        'rivals': rivals,
        'count': len(rivals)
    })


@rival_bp.route('/api/rival/cup')
@premium_required()
def api_get_cup():
    """API: Get FPL Cup opponent"""
    team_id = session.get('fpl_team_id')
    if not team_id:
        return jsonify({'error': 'No team connected'}), 401

    rival_service = get_rival_service()
    cup_opponent = rival_service.get_cup_opponent(team_id)

    if cup_opponent:
        return jsonify({
            'has_opponent': True,
            'opponent': cup_opponent
        })
    else:
        return jsonify({
            'has_opponent': False,
            'message': 'No active FPL Cup match'
        })


@rival_bp.route('/api/rival/compare/<int:opponent_id>')
@premium_required()
def api_compare(opponent_id):
    """API: Get comparison data for opponent"""
    team_id = session.get('fpl_team_id')
    if not team_id:
        return jsonify({'error': 'No team connected'}), 401

    rival_service = get_rival_service()
    fpl_service = get_fpl_service()

    current_gw = fpl_service.get_current_gameweek()
    bootstrap = FPLAPIClient().get_bootstrap_static()
    current_event = next((e for e in (bootstrap or {}).get('events', []) if e['id'] == current_gw), None)
    gw_to_use = current_gw + 1 if (current_event and current_event.get('finished', False)) else current_gw

    my_squad = rival_service.get_squad_with_details(team_id, gw_to_use)
    opponent_squad = rival_service.get_squad_with_details(opponent_id, gw_to_use)

    if not my_squad or not opponent_squad:
        return jsonify({'error': 'Could not fetch squad data'}), 404

    comparison = rival_service.compare_squads(my_squad, opponent_squad)
    strategy = rival_service.calculate_strategy(comparison)

    return jsonify({
        'my_squad': {
            'team_name': my_squad['team_name'],
            'player_name': my_squad['player_name'],
            'total_points': my_squad['total_points'],
            'overall_rank': my_squad['overall_rank'],
        },
        'opponent_squad': {
            'team_name': opponent_squad['team_name'],
            'player_name': opponent_squad['player_name'],
            'total_points': opponent_squad['total_points'],
            'overall_rank': opponent_squad['overall_rank'],
        },
        'comparison': {
            'shared_count': comparison['shared_count'],
            'my_differential_count': comparison['my_differential_count'],
            'opponent_differential_count': comparison['opponent_differential_count'],
            'points_gap': comparison['points_gap'],
            'captain_same': comparison['captain_same'],
        },
        'strategy': strategy
    })


@rival_bp.route('/rival/clear')
def clear_rival():
    """Clear rival from session"""
    session.pop('rival_team_id', None)
    session.pop('rival_team_name', None)
    flash('Rival cleared', 'success')
    return redirect(url_for('rival.rival'))
