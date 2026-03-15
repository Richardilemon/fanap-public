"""
Settings routes - App preferences and configuration
"""
import logging
from flask import Blueprint, render_template, request, redirect, url_for, session, flash

logger = logging.getLogger(__name__)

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
        'experience_level': session.get('experience_level', 'intermediate'),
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

    # Experience level
    level = request.form.get('experience_level')
    if level in ('beginner', 'intermediate', 'advanced'):
        try:
            from services.onboarding import get_onboarding_service
            svc = get_onboarding_service()
            svc.set_experience_level(session.get('user_id'), session, level)
        except Exception:
            session['experience_level'] = level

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


def _get_archetype_display(archetype_key):
    """Return display info for a manager archetype"""
    archetypes = {
        'template_follower': {
            'name': 'Template Follower',
            'icon': 'groups',
            'color': 'blue',
            'tagline': 'Safety in numbers',
            'description': 'You follow the crowd — popular captains, high-ownership players, and proven template picks. Consistency is your strength.',
        },
        'contrarian': {
            'name': 'Contrarian',
            'icon': 'trending_flat',
            'color': 'purple',
            'tagline': 'Zig when they zag',
            'description': 'You thrive on differentials and unpopular picks. When the herd goes left, you go right — and it often pays off.',
        },
        'form_chaser': {
            'name': 'Form Chaser',
            'icon': 'local_fire_department',
            'color': 'orange',
            'tagline': 'Riding the hot streak',
            'description': 'You chase the latest in-form players, always looking for the next bandwagon. Your transfers follow the momentum.',
        },
        'fixture_trader': {
            'name': 'Fixture Trader',
            'icon': 'calendar_month',
            'color': 'green',
            'tagline': 'Planning three moves ahead',
            'description': 'You plan transfers around fixture swings — selling into tough runs and buying into green patches. Strategic and patient.',
        },
        'reactive_manager': {
            'name': 'Reactive Manager',
            'icon': 'bolt',
            'color': 'red',
            'tagline': 'Gut instinct over data',
            'description': 'You react quickly to bad results with multiple transfers. Your instinct drives decisions — sometimes brilliant, sometimes costly.',
        },
        'aggressive_trader': {
            'name': 'Aggressive Trader',
            'icon': 'swap_horiz',
            'color': 'yellow',
            'tagline': 'No risk, no reward',
            'description': 'You take hits freely, always chasing the optimal squad. You believe the right transfers pay for themselves.',
        },
        'set_and_forget': {
            'name': 'Set & Forget',
            'icon': 'lock',
            'color': 'teal',
            'tagline': 'Trust the process',
            'description': 'You rarely tinker. You trust your squad and let the points come. Patience is your superpower.',
        },
        'balanced': {
            'name': 'Balanced Manager',
            'icon': 'balance',
            'color': 'teal',
            'tagline': 'Jack of all trades',
            'description': 'You blend multiple strategies — a bit of template, a touch of differential, some form chasing. Versatile and adaptable.',
        },
    }
    return archetypes.get(archetype_key, {
        'name': archetype_key.replace('_', ' ').title() if archetype_key else 'Unknown',
        'icon': 'fingerprint',
        'color': 'gray',
        'tagline': 'Still reading your data...',
        'description': 'We need more gameweek data to classify your play style.',
    })


@settings_bp.route('/manager-dna')
def manager_dna():
    """Manager DNA — behavioral profile page"""
    from services.manager_dna import get_dna_service
    from services.herd_pressure import HerdPressureService
    from services.fpl_data import get_fpl_service

    # Gate: require team connection
    if 'fpl_team_id' not in session:
        return redirect(url_for('my_team.connect'))

    team_id = session['fpl_team_id']
    user_id = session.get('user_id')

    dna_service = get_dna_service()
    fpl_service = get_fpl_service()

    # Sync if stale (requires user_id)
    sync_status = {'recorded_gws': 0, 'available_gws': 0, 'sync_complete': False}
    if user_id:
        try:
            sync_status = dna_service.get_sync_status(user_id)
            if not sync_status.get('sync_complete'):
                dna_service.sync_manager_decisions(user_id, team_id)
        except Exception as e:
            logger.error(f"Manager DNA sync error: {e}")

    # Fetch all data, each wrapped in try/except
    profile = None
    recent_decisions = None
    streak = None

    if user_id:
        try:
            profile = dna_service.get_profile(user_id)
        except Exception as e:
            logger.error(f"Manager DNA get_profile error: {e}")

        try:
            recent_decisions = dna_service.get_recent_decisions(user_id, limit=5)
        except Exception as e:
            logger.error(f"Manager DNA get_recent_decisions error: {e}")

        try:
            streak = dna_service.get_decision_streak(user_id)
        except Exception as e:
            logger.error(f"Manager DNA get_decision_streak error: {e}")

    transfer_outcomes = None
    try:
        transfer_outcomes = dna_service.analyze_transfer_outcomes(team_id)
    except Exception as e:
        logger.error(f"Manager DNA transfer_outcomes error: {e}")

    timing = None
    try:
        timing = dna_service.analyze_transfer_timing_intelligence(team_id)
    except Exception as e:
        logger.error(f"Manager DNA timing error: {e}")

    anti_template = None
    try:
        current_gw = fpl_service.get_current_gameweek()
        # Get current squad player IDs for anti-template analysis
        from scripts.fpl_api_client import FPLAPIClient
        client = FPLAPIClient()
        bootstrap = client.get_bootstrap_static()
        current_event = next((e for e in (bootstrap or {}).get('events', []) if e['id'] == current_gw), None)
        gw_finished = current_event and current_event.get('finished', False)

        picks_data = client.get_team_picks(team_id, current_gw)
        if gw_finished:
            next_picks = client.get_team_picks(team_id, current_gw + 1)
            if next_picks and next_picks.get('picks'):
                picks_data = next_picks

        player_ids = [p['element'] for p in picks_data.get('picks', [])] if picks_data else []
        if player_ids:
            herd_service = HerdPressureService()
            anti_template = herd_service.get_anti_template_analysis(player_ids, current_gw)
    except Exception as e:
        logger.error(f"Manager DNA anti_template error: {e}")

    # Build archetype display
    archetype_key = profile.get('manager_archetype', 'balanced') if profile else None
    archetype_display = _get_archetype_display(archetype_key) if archetype_key else None

    return render_template(
        'manager_dna.html',
        profile=profile,
        archetype=archetype_display,
        recent_decisions=recent_decisions,
        streak=streak,
        transfer_outcomes=transfer_outcomes,
        timing=timing,
        anti_template=anti_template,
        sync_status=sync_status,
        active_page='manager_dna'
    )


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
