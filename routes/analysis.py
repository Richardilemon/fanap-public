"""
Analysis routes - Discovery, Comparison, Player Research
"""
from flask import Blueprint, render_template, request, session
from services.fpl_data import get_fpl_service
from scripts.fpl_api_client import FPLAPIClient
import time

analysis_bp = Blueprint('analysis', __name__, url_prefix='/analysis')

# Shared FPL client
_fpl_client = None


def get_fpl_client() -> FPLAPIClient:
    """Get shared FPL client"""
    global _fpl_client
    if _fpl_client is None:
        _fpl_client = FPLAPIClient()
    return _fpl_client


def get_player_id_map():
    """Get mapping of player names to IDs (includes web_name and full name)"""
    try:
        client = get_fpl_client()
        bootstrap = client.get_bootstrap_static()
        if not bootstrap:
            return {}

        name_to_id = {}
        for player in bootstrap.get('elements', []):
            player_id = player['id']
            # Map web_name (e.g., "Haaland")
            web_name = player.get('web_name', '').lower()
            if web_name:
                name_to_id[web_name] = player_id
            # Map full name (e.g., "Erling Haaland")
            full_name = f"{player.get('first_name', '')} {player.get('second_name', '')}".strip().lower()
            if full_name:
                name_to_id[full_name] = player_id
        return name_to_id
    except Exception:
        return {}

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


@analysis_bp.route('/')
def analysis_index():
    """Redirect to discovery page"""
    return render_template('analysis1.html', active_page='analysis', active_sub='discovery')


@analysis_bp.route('/discovery')
def discovery():
    """Hidden Gems / Discovery page with composite gem scoring"""
    service = get_fpl_service()

    # Get filter parameters
    max_ownership = request.args.get('max_own', type=float, default=5.0)
    position = request.args.get('pos', default=None)
    if position and position.upper() not in ('GK', 'DEF', 'MID', 'FWD'):
        position = None

    # Cache hidden gems by ownership + position filter
    cache_key = f'gems_{max_ownership}_{position}'
    gems = cached_data(cache_key, lambda: service.get_hidden_gems(
        max_ownership=max_ownership, limit=15, position=position
    ))

    # Cache FDR matrix and use it to add fixture dots to gems (avoids N+1 queries)
    fdr_matrix = cached_data('fdr_matrix', lambda: service.get_fixture_difficulty_matrix(3))

    # Map team fixtures from FDR matrix (use short_name to match hidden gems)
    team_fixtures_map = {}
    dgw_teams = set()
    for team_data in fdr_matrix.get('teams', []):
        short_name = team_data.get('short_name', '')
        team_fixtures_map[short_name] = team_data.get('fixtures', [])[:3]
        # Check if first fixture is a DGW
        first_fix = team_data.get('fixtures', [None])[0]
        if first_fix and first_fix.get('is_dgw'):
            dgw_teams.add(short_name)

    # Get watchlist and player ID mapping
    watchlist = session.get('watchlist', [])
    name_to_id = get_player_id_map()

    # Add fixtures and watchlist status to each gem from cached FDR matrix
    for gem in gems:
        gem_team = gem.get('team', '')
        gem['fixtures'] = team_fixtures_map.get(gem_team, [])
        # Add player_id and watchlist status
        player_name = gem.get('player_name', '').lower()
        gem['player_id'] = name_to_id.get(player_name)
        gem['in_watchlist'] = gem.get('player_id') in watchlist

    # Calculate summary stats
    summary = {
        'count': len(gems),
        'avg_price': round(sum(g['current_price'] for g in gems) / len(gems), 1) if gems else 0,
        'avg_points': round(sum(g['points_last_5'] for g in gems) / len(gems), 1) if gems else 0,
        'avg_gem_score': round(sum(g['gem_score'] for g in gems) / len(gems), 1) if gems else 0
    }

    return render_template(
        'analysis1.html',
        gems=gems,
        summary=summary,
        max_ownership=max_ownership,
        position=position,
        watchlist=watchlist,
        dgw_teams=dgw_teams,
        active_page='analysis',
        active_sub='discovery'
    )


@analysis_bp.route('/compare')
def compare():
    """Player Comparison page"""
    service = get_fpl_service()

    # Get player names from query params
    player1_name = request.args.get('p1', default='')
    player2_name = request.args.get('p2', default='')

    comparison = None
    player1_fixtures = []
    player2_fixtures = []

    if player1_name and player2_name:
        # Cache comparison by player pair
        cache_key = f'compare_{player1_name}_{player2_name}'
        comparison = cached_data(cache_key, lambda: service.compare_players(player1_name, player2_name))

        if comparison and len(comparison) >= 1:
            # Cache fixtures for player 1
            p1_fix_key = f'player_fix_{player1_name}'
            player1_fixtures = cached_data(p1_fix_key, lambda: service.get_player_fixtures(player1_name, next_n=5))

        if comparison and len(comparison) >= 2:
            # Cache fixtures for player 2
            p2_fix_key = f'player_fix_{player2_name}'
            player2_fixtures = cached_data(p2_fix_key, lambda: service.get_player_fixtures(player2_name, next_n=5))

    return render_template(
        'analysis2.html',
        player1_name=player1_name,
        player2_name=player2_name,
        comparison=comparison,
        player1_fixtures=player1_fixtures or [],
        player2_fixtures=player2_fixtures or [],
        active_page='analysis',
        active_sub='compare'
    )


@analysis_bp.route('/player')
def player_research():
    """Player Research / Deep Dive page"""
    from flask import session
    from scripts.fpl_api_client import FPLAPIClient

    service = get_fpl_service()

    player_name = request.args.get('name', default='')

    player_data = None
    player_form = []
    player_fixtures = []
    player_id = None
    in_watchlist = False
    predicted_points = None

    if player_name:
        # Cache player stats
        stats_key = f'player_stats_{player_name}'
        player_data = cached_data(stats_key, lambda: service.get_player_stats(player_name))

        # Cache recent form
        form_key = f'player_form_{player_name}'
        player_form = cached_data(form_key, lambda: service.get_player_form(player_name, last_n_games=10))

        # Cache upcoming fixtures
        fix_key = f'player_fix_{player_name}'
        player_fixtures = cached_data(fix_key, lambda: service.get_player_fixtures(player_name, next_n=5))

        # Calculate predicted points based on PPG and FDR
        if player_data and player_fixtures:
            ppg = float(player_data.get('points_per_game', 0) or 0)
            if ppg > 0:
                predictions = []
                total_predicted = 0
                for fix in player_fixtures:
                    fdr = fix.get('difficulty', 3)
                    # FDR multiplier: easy (1-2) = 1.3x, medium (3) = 1.0x, hard (4-5) = 0.75x
                    if fdr <= 2:
                        multiplier = 1.3
                    elif fdr == 3:
                        multiplier = 1.0
                    else:
                        multiplier = 0.75
                    gw_pred = round(ppg * multiplier, 1)
                    total_predicted += gw_pred
                    predictions.append({
                        'gameweek': fix.get('gameweek'),
                        'opponent': fix.get('opponent'),
                        'venue': fix.get('venue'),
                        'difficulty': fdr,
                        'predicted': gw_pred
                    })
                predicted_points = {
                    'ppg': ppg,
                    'total': round(total_predicted, 1),
                    'fixtures': predictions
                }

        # Check if player is in watchlist
        try:
            client = FPLAPIClient()
            bootstrap = client.get_bootstrap_static()
            if bootstrap:
                for p in bootstrap.get('elements', []):
                    if (p.get('web_name', '').lower() == player_name.lower() or
                        f"{p.get('first_name', '')} {p.get('second_name', '')}".lower() == player_name.lower()):
                        player_id = p['id']
                        break

                if player_id:
                    watchlist = session.get('watchlist', [])
                    in_watchlist = player_id in watchlist
        except Exception as e:
            print(f"Error checking watchlist: {e}")

    return render_template(
        'analysis3.html',
        player_name=player_name,
        player=player_data,
        player_id=player_id,
        in_watchlist=in_watchlist,
        form=player_form or [],
        fixtures=player_fixtures or [],
        predicted_points=predicted_points,
        active_page='analysis',
        active_sub='player'
    )
