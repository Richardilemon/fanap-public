"""
Settings routes - App preferences and configuration
"""
from flask import Blueprint, render_template, request, redirect, url_for, session, flash

settings_bp = Blueprint('settings', __name__)


@settings_bp.route('/settings')
def settings():
    """Settings page"""
    # Get current settings from session
    settings_data = {
        'default_position': session.get('default_position', 'all'),
        'show_xg_stats': session.get('show_xg_stats', True),
        'compact_tables': session.get('compact_tables', False),
        'fdr_lookahead': session.get('fdr_lookahead', 5),
    }

    # Check if team is connected
    team_connected = 'fpl_team_id' in session
    team_id = session.get('fpl_team_id')

    return render_template(
        'settings.html',
        settings=settings_data,
        team_connected=team_connected,
        team_id=team_id,
        active_page='settings'
    )


@settings_bp.route('/settings/save', methods=['POST'])
def save_settings():
    """Save settings to session"""
    # Save preferences
    session['default_position'] = request.form.get('default_position', 'all')
    session['show_xg_stats'] = request.form.get('show_xg_stats') == 'on'
    session['compact_tables'] = request.form.get('compact_tables') == 'on'
    session['fdr_lookahead'] = int(request.form.get('fdr_lookahead', 5))

    flash('Settings saved successfully', 'success')
    return redirect(url_for('settings.settings'))


@settings_bp.route('/settings/clear-cache', methods=['POST'])
def clear_cache():
    """Clear application cache"""
    # Clear all module caches
    from routes.league import _cache as league_cache, _cache_time as league_cache_time
    from routes.fixtures import _cache as fixtures_cache, _cache_time as fixtures_cache_time
    from routes.analysis import _cache as analysis_cache, _cache_time as analysis_cache_time
    from routes.transfers import _cache as transfers_cache, _cache_time as transfers_cache_time

    league_cache.clear()
    league_cache_time.clear()
    fixtures_cache.clear()
    fixtures_cache_time.clear()
    analysis_cache.clear()
    analysis_cache_time.clear()
    transfers_cache.clear()
    transfers_cache_time.clear()

    flash('Cache cleared successfully', 'success')
    return redirect(url_for('settings.settings'))


@settings_bp.route('/profile')
def profile():
    """Profile page - show FPL manager details"""
    from scripts.fpl_api_client import FPLAPIClient
    from services.fpl_data import get_fpl_service

    # Check if team is connected
    if 'fpl_team_id' not in session:
        return redirect(url_for('my_team.connect'))

    team_id = session.get('fpl_team_id')
    client = FPLAPIClient()
    service = get_fpl_service()

    # Get team info
    team_info = client.get_team_info(team_id)
    if not team_info:
        flash('Could not fetch team data', 'error')
        return redirect(url_for('settings.settings'))

    # Get current gameweek
    current_gw = service.get_current_gameweek()

    # Get team history for detailed stats
    team_history = client.get_team_history(team_id)

    # Get current GW data
    my_team_data = client.get_team_picks(team_id, current_gw)
    entry_history = my_team_data.get('entry_history', {}) if my_team_data else {}

    # Build profile data
    profile_data = {
        'team_id': team_id,
        'team_name': team_info.get('name', 'Unknown'),
        'manager_name': f"{team_info.get('player_first_name', '')} {team_info.get('player_last_name', '')}".strip(),
        'region': team_info.get('player_region_name', 'Unknown'),
        'started_event': team_info.get('started_event', 1),
        'favourite_team': team_info.get('favourite_team'),
        # Current season stats
        'total_points': team_info.get('summary_overall_points', 0),
        'overall_rank': team_info.get('summary_overall_rank', 0),
        'gw_points': entry_history.get('points', 0),
        'gw_rank': entry_history.get('rank', 0),
        'team_value': entry_history.get('value', 0) / 10 if entry_history.get('value') else 0,
        'bank': entry_history.get('bank', 0) / 10 if entry_history.get('bank') else 0,
        'total_transfers': team_info.get('last_deadline_total_transfers', 0),
    }

    # Get season history
    past_seasons = []
    if team_history and team_history.get('past'):
        for season in team_history['past']:
            past_seasons.append({
                'season': season.get('season_name', ''),
                'points': season.get('total_points', 0),
                'rank': season.get('rank', 0),
            })

    # Get chips used
    chips_used = []
    if team_history and team_history.get('chips'):
        for chip in team_history['chips']:
            chips_used.append({
                'name': chip.get('name', ''),
                'gameweek': chip.get('event', 0),
            })

    return render_template(
        'profile.html',
        profile=profile_data,
        past_seasons=past_seasons,
        chips_used=chips_used,
        active_page='profile'
    )
