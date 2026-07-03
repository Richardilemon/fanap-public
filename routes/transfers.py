"""
Transfer Market routes - player analysis and transfer suggestions
"""
import logging
from flask import Blueprint, render_template, request, session
from services.fpl_data import get_fpl_service
from services.prediction_feedback import get_fdr_multiplier
from services.season import get_current_season
from scripts.fpl_api_client import FPLAPIClient
from concurrent.futures import ThreadPoolExecutor
from services.cache import cached as _shared_cached
from services.jwt_store import retrieve as _jwt_retrieve
from services.subscription_service import premium_required

logger = logging.getLogger(__name__)

transfers_bp = Blueprint('transfers', __name__)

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
        logger.warning("player id map build failed", exc_info=True)
        return {}

def cached_data(key, fetch_func):
    """Delegate to shared cache module (300s TTL)."""
    return _shared_cached(key, fetch_func, ttl=300)


def _fetch_penalty_takers() -> list:
    """Return penalty takers for the current season, ordered by team."""
    try:
        import os
        import psycopg2
        from scripts.utils.infer_season import infer_season
        season = infer_season()
        conn = psycopg2.connect(os.getenv('DATABASE_URL'), sslmode='require')
        with conn.cursor() as cur:
            cur.execute("""
                SELECT team_name, player_name, confidence
                FROM penalty_takers
                WHERE season = %s AND priority = 1
                ORDER BY team_name
            """, (season,))
            rows = cur.fetchall()
        conn.close()
        return [{'team': t, 'player': p, 'confidence': c} for t, p, c in rows]
    except Exception:
        logger.warning("penalty takers lookup failed", exc_info=True)
        return []


def search_player_transfers(query: str) -> dict:
    """Search for a player and return their transfer activity data"""
    try:
        client = get_fpl_client()
        bootstrap = client.get_bootstrap_static()
        if not bootstrap:
            return None

        players = bootstrap.get('elements', [])
        teams = {t['id']: t for t in bootstrap.get('teams', [])}
        positions = {1: 'GK', 2: 'DEF', 3: 'MID', 4: 'FWD'}

        # Search for player (case-insensitive) with priority:
        # 1. Exact web_name match
        # 2. Exact full_name match
        # 3. Partial match, prioritized by total_points
        query_lower = query.lower()
        matched_player = None
        partial_matches = []

        for p in players:
            web_name = p.get('web_name', '').lower()
            full_name = f"{p.get('first_name', '')} {p.get('second_name', '')}".lower()

            # Exact match - highest priority
            if query_lower == web_name or query_lower == full_name:
                matched_player = p
                break
            # Partial match - collect for later sorting
            elif query_lower in web_name or query_lower in full_name:
                partial_matches.append(p)

        # If no exact match, get best partial match by total points
        if not matched_player and partial_matches:
            matched_player = max(partial_matches, key=lambda x: x.get('total_points', 0))

        if not matched_player:
            return {'found': False, 'query': query}

        team = teams.get(matched_player.get('team'), {})
        transfers_in = matched_player.get('transfers_in_event', 0)
        transfers_out = matched_player.get('transfers_out_event', 0)
        net_transfers = transfers_in - transfers_out

        return {
            'found': True,
            'query': query,
            'player': {
                'id': matched_player.get('id'),
                'name': matched_player.get('web_name'),
                'full_name': f"{matched_player.get('first_name', '')} {matched_player.get('second_name', '')}".strip(),
                'team': team.get('short_name', 'UNK'),
                'team_full': team.get('name', 'Unknown'),
                'position': positions.get(matched_player.get('element_type'), 'UNK'),
                'price': matched_player.get('now_cost', 0) / 10,
                'form': float(matched_player.get('form', 0)),
                'total_points': matched_player.get('total_points', 0),
                'ownership': float(matched_player.get('selected_by_percent', 0)),
                'transfers_in': transfers_in,
                'transfers_out': transfers_out,
                'net_transfers': net_transfers,
                'is_rising': net_transfers > 50000,
                'is_falling': net_transfers < -50000,
                'status': matched_player.get('status', 'a'),
                'news': matched_player.get('news', ''),
                'chance_of_playing': matched_player.get('chance_of_playing_next_round'),
            }
        }
    except Exception as e:
        logger.warning("player search failed", exc_info=True)
        return None


@transfers_bp.route('/transfers')
def transfers():
    """Transfer Market page - player values, form, and transfer targets"""
    service = get_fpl_service()

    # Get filter
    position_filter = request.args.get('pos', 'all')
    pos_arg = position_filter if position_filter != 'all' else None

    # Get current gameweek first (others may depend on it indirectly)
    current_gw = cached_data('current_gw', lambda: service.get_current_gameweek())

    # --- Parallel data fetches ---
    cache_key = f'top_players_30_{position_filter}'
    diff_cache_key = f'differentials_{position_filter}'

    def fetch_top_players():
        return cached_data(cache_key, lambda: service.get_top_points(30, position=pos_arg))

    def fetch_differentials():
        return cached_data(diff_cache_key, lambda: service.get_hidden_gems(max_ownership=10.0, limit=10, position=pos_arg))

    def fetch_fdr_matrix():
        return cached_data('fdr_matrix_5', lambda: service.get_fixture_difficulty_matrix(5))

    def fetch_transfer_movers():
        def get_transfer_movers():
            try:
                client = get_fpl_client()
                bootstrap = client.get_bootstrap_static()
                if not bootstrap:
                    return [], []

                players = bootstrap.get('elements', [])
                teams = {t['id']: t['short_name'] for t in bootstrap.get('teams', [])}
                positions = {1: 'GK', 2: 'DEF', 3: 'MID', 4: 'FWD'}

                transfers_in = sorted(players, key=lambda x: x.get('transfers_in_event', 0), reverse=True)[:5]
                transfers_out = sorted(players, key=lambda x: x.get('transfers_out_event', 0), reverse=True)[:5]

                risers = []
                for p in transfers_in:
                    transfers = p.get('transfers_in_event', 0)
                    if transfers > 0:
                        risers.append({
                            'name': p.get('web_name'),
                            'team': teams.get(p.get('team'), ''),
                            'position': positions.get(p.get('element_type'), ''),
                            'transfers': transfers,
                            'net_transfers': p.get('transfers_in_event', 0) - p.get('transfers_out_event', 0)
                        })

                fallers = []
                for p in transfers_out:
                    transfers = p.get('transfers_out_event', 0)
                    if transfers > 0:
                        fallers.append({
                            'name': p.get('web_name'),
                            'team': teams.get(p.get('team'), ''),
                            'position': positions.get(p.get('element_type'), ''),
                            'transfers': transfers,
                            'net_transfers': p.get('transfers_in_event', 0) - p.get('transfers_out_event', 0)
                        })

                return risers, fallers
            except Exception as e:
                logger.warning("transfer movers fetch failed", exc_info=True)
                return [], []

        return cached_data('transfer_movers', get_transfer_movers)

    def fetch_player_id_map():
        return get_player_id_map()

    # NOTE: Functions submitted here must NOT access Flask request context (request, session, g).
    with ThreadPoolExecutor(max_workers=5) as executor:
        future_top = executor.submit(fetch_top_players)
        future_diff = executor.submit(fetch_differentials)
        future_fdr = executor.submit(fetch_fdr_matrix)
        future_movers = executor.submit(fetch_transfer_movers)
        future_ids = executor.submit(fetch_player_id_map)

        top_players = future_top.result()
        differentials = future_diff.result()
        fdr_matrix = future_fdr.result()
        price_risers, price_fallers = future_movers.result()
        name_to_id = future_ids.result()

    # Mispricing detection
    mispriced_player_ids = set()
    mispriced_players = []
    try:
        from services.mispricing import get_mispricing_service
        mp_svc = get_mispricing_service()
        mispriced_player_ids = mp_svc.get_mispriced_player_ids(current_gw, get_current_season())
        mispriced_players = mp_svc.get_mispriced_players(current_gw, get_current_season(), limit=8)
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning(f"Mispricing error: {e}")

    # Build team fixtures map (keyed by short_name to match player data)
    team_fixtures_map = {}
    dgw_teams = set()
    for team_data in fdr_matrix.get('teams', []):
        short_name = team_data.get('short_name', '')
        team_fixtures_map[short_name] = team_data.get('fixtures', [])[:5]
        first_fix = team_data.get('fixtures', [None])[0]
        if first_fix and first_fix.get('is_dgw'):
            dgw_teams.add(short_name)

    # Substitute mispriced players list when filter is active
    if position_filter == 'mispriced':
        top_players = mispriced_players

    # Add fixtures and predicted points to top players
    for player in top_players:
        team_name = player.get('team', '')
        player['fixtures'] = team_fixtures_map.get(team_name, [])
        games = player.get('games', 1)
        if games > 0:
            player['form'] = round(player['total_points'] / games, 1)
        else:
            player['form'] = 0

        ppg = player['form']
        predicted_total = 0
        predictions_breakdown = []
        fixtures = player['fixtures'][:5]
        for fix in fixtures:
            fdr = fix.get('difficulty', 3)
            multiplier = get_fdr_multiplier(fdr)
            gw_pred = round(ppg * multiplier, 1)
            predicted_total += gw_pred
            predictions_breakdown.append({
                'gameweek': fix.get('gameweek'),
                'opponent': fix.get('opponent'),
                'venue': fix.get('venue'),
                'difficulty': fdr,
                'predicted': gw_pred
            })
        player['predicted_pts'] = round(predicted_total, 1) if fixtures else None
        player['predictions'] = predictions_breakdown

    # Add fixtures and predicted points to differentials
    for diff in differentials:
        team_name = diff.get('team', '')
        diff['fixtures'] = team_fixtures_map.get(team_name, [])
        ppg = diff.get('points_last_5', 0) / 5 if diff.get('points_last_5') else 0
        predicted_total = 0
        predictions_breakdown = []
        fixtures = diff['fixtures'][:5]
        for fix in fixtures:
            fdr = fix.get('difficulty', 3)
            multiplier = get_fdr_multiplier(fdr)
            gw_pred = round(ppg * multiplier, 1)
            predicted_total += gw_pred
            predictions_breakdown.append({
                'gameweek': fix.get('gameweek'),
                'opponent': fix.get('opponent'),
                'venue': fix.get('venue'),
                'difficulty': fdr,
                'predicted': gw_pred
            })
        diff['predicted_pts'] = round(predicted_total, 1) if fixtures else None
        diff['predictions'] = predictions_breakdown

    # Get watchlist
    watchlist = session.get('watchlist', [])

    # Add player_id to top_players and check watchlist status
    for player in top_players:
        player_name = player.get('player_name', '').lower()
        player['player_id'] = name_to_id.get(player_name)
        player['in_watchlist'] = player.get('player_id') in watchlist

    # Add player_id to differentials and check watchlist status
    for diff in differentials:
        diff_name = diff.get('player_name', '').lower()
        diff['player_id'] = name_to_id.get(diff_name)
        diff['in_watchlist'] = diff.get('player_id') in watchlist

    # Get player search result if query provided
    player_search = None
    search_query = request.args.get('player', '').strip()
    if search_query:
        player_search = search_player_transfers(search_query)

    return render_template(
        'transfer_market.html',
        gameweek=current_gw,
        next_gw=current_gw + 1,
        top_players=top_players[:15],
        differentials=differentials[:5],
        price_risers=price_risers,
        price_fallers=price_fallers,
        position_filter=position_filter,
        watchlist=watchlist,
        player_search=player_search,
        search_query=search_query,
        dgw_teams=dgw_teams,
        active_page='transfers',
        mispriced_player_ids=mispriced_player_ids,
        mispriced_players=mispriced_players
    )


@transfers_bp.route('/transfers/api/transfer-dna')
@premium_required(allow_gw_pass=False)
def api_transfer_dna():
    """AJAX endpoint: returns rendered Transfer DNA HTML"""
    if 'fpl_team_id' not in session:
        return '', 204
    try:
        from services.manager_dna import get_dna_service
        dna_service = get_dna_service()
        team_id = session.get('fpl_team_id')
        transfer_dna = dna_service.analyze_transfer_outcomes(team_id)
        return render_template('partials/transfer_dna.html', transfer_dna=transfer_dna)
    except Exception as e:
        logger.warning("transfer DNA partial failed", exc_info=True)
        return '', 204


@transfers_bp.route('/transfers/api/anti-template')
@premium_required(allow_gw_pass=False)
def api_anti_template():
    """AJAX endpoint: returns rendered Anti-Template HTML"""
    if 'fpl_team_id' not in session:
        return '', 204
    try:
        from services.herd_pressure import get_herd_service
        herd_service = get_herd_service()
        team_id = session.get('fpl_team_id')
        service = get_fpl_service()
        current_gw = cached_data('current_gw', lambda: service.get_current_gameweek())

        client = get_fpl_client()
        bootstrap = client.get_bootstrap_static()
        current_event = next((e for e in (bootstrap or {}).get('events', []) if e['id'] == current_gw), None)
        gw_finished = current_event and current_event.get('finished', False)

        picks_data = client.get_team_picks(team_id, current_gw)
        if gw_finished:
            next_picks = client.get_team_picks(team_id, current_gw + 1)
            if next_picks and next_picks.get('picks'):
                picks_data = next_picks

        user_player_ids = [p['element'] for p in picks_data.get('picks', [])] if picks_data else []

        anti_template = herd_service.get_anti_template_analysis(user_player_ids, current_gw)
        return render_template('partials/anti_template.html', anti_template=anti_template)
    except Exception as e:
        logger.warning("anti-template partial failed", exc_info=True)
        return '', 204


@transfers_bp.route('/transfers/api/timing-intel')
@premium_required(allow_gw_pass=False)
def api_timing_intel():
    """AJAX endpoint: returns rendered Timing Intelligence HTML"""
    if 'fpl_team_id' not in session:
        return '', 204
    try:
        from services.manager_dna import get_dna_service
        dna_service = get_dna_service()
        team_id = session.get('fpl_team_id')
        timing_intel = dna_service.analyze_transfer_timing_intelligence(team_id)
        return render_template('partials/timing_intel.html', timing_intel=timing_intel)
    except Exception as e:
        logger.warning("timing intel partial failed", exc_info=True)
        return '', 204


@transfers_bp.route('/transfers/recommendations')
@premium_required()
def transfer_recommendations():
    """AI Transfer Recommendations - personalized by Manager DNA"""
    from flask import redirect, url_for
    from services.transfer_recommendations import get_recommendation_service, clear_recommendation_cache

    # Require connected team
    if 'fpl_team_id' not in session:
        return redirect(url_for('my_team.connect'))

    team_id = session.get('fpl_team_id')
    service = get_fpl_service()
    current_gw = cached_data('current_gw', lambda: service.get_current_gameweek())

    # Check for force refresh
    force_refresh = request.args.get('refresh') == '1'
    if force_refresh:
        clear_recommendation_cache(team_id)

    # Get DNA profile if user_id is available
    dna_profile = None
    dna_archetype = None
    if session.get('user_id'):
        try:
            from services.manager_dna import get_dna_service
            dna_service = get_dna_service()
            dna_profile = dna_service.get_profile(session.get('user_id'))
            if dna_profile:
                dna_archetype = dna_profile.get('manager_archetype')
        except Exception as e:
            logger.warning("DNA profile fetch failed", exc_info=True)

    # Get recommendations
    rec_service = get_recommendation_service()
    recommendations = rec_service.get_recommendations(
        team_id=team_id,
        dna_profile=dna_profile,
        horizon_gws=5,
        force_refresh=force_refresh,
        user_id=session.get('user_id'),
        current_gw=current_gw,
        jwt_token=_jwt_retrieve(session.get('fpl_jwt_ref'))
    )

    # Get team info for display
    client = get_fpl_client()
    team_info = client.get_team_info(team_id)
    team_name = team_info.get('name', 'Your Team') if team_info else 'Your Team'

    # Resolve archetype display name + description from the single source of
    # truth (services.manager_dna) so labels match the DNA page and dashboard.
    from services.manager_dna import get_archetype_display, ManagerDNAService
    dna_archetype_name = get_archetype_display(dna_archetype)['name'] if dna_archetype else None
    archetype_desc = ManagerDNAService.ARCHETYPES.get(dna_archetype, 'Balanced approach')

    # Get DGW teams for badge display
    fdr_matrix = cached_data('fdr_matrix_5', lambda: service.get_fixture_difficulty_matrix(5))
    rec_dgw_teams = set()
    for team_data in fdr_matrix.get('teams', []):
        first_fix = team_data.get('fixtures', [None])[0]
        if first_fix and first_fix.get('is_dgw'):
            rec_dgw_teams.add(team_data['short_name'])

    penalty_takers_list = _shared_cached('penalty_takers_transfers', _fetch_penalty_takers, ttl=3600)

    return render_template(
        'transfer_recommendations.html',
        gameweek=current_gw,
        recommendations=recommendations,
        team_name=team_name,
        dna_archetype=dna_archetype,
        dna_archetype_name=dna_archetype_name,
        archetype_description=archetype_desc,
        dgw_teams=rec_dgw_teams,
        penalty_takers_list=penalty_takers_list,
        active_page='transfers'
    )


@transfers_bp.route('/transfers/results')
def transfer_results_partial():
    """HTMX partial for the Top Performers table on the transfer market page."""
    service = get_fpl_service()
    position = request.args.get('position', 'all')
    pos_arg = position if position not in ('all', 'mispriced') else None
    sort_by = request.args.get('sort', 'form')

    fdr_matrix = cached_data('fdr_matrix_5', lambda: service.get_fixture_difficulty_matrix(5))
    team_fixtures_map = {}
    dgw_teams = set()
    for team_data in fdr_matrix.get('teams', []):
        short_name = team_data.get('short_name', '')
        team_fixtures_map[short_name] = team_data.get('fixtures', [])[:5]
        first_fix = team_data.get('fixtures', [None])[0]
        if first_fix and first_fix.get('is_dgw'):
            dgw_teams.add(short_name)

    # Mispriced filter
    mispriced_player_ids = set()
    if position == 'mispriced':
        try:
            from services.mispricing import get_mispricing_service
            current_gw = cached_data('current_gw', lambda: service.get_current_gameweek())
            mp_svc = get_mispricing_service()
            mispriced_player_ids = mp_svc.get_mispriced_player_ids(current_gw, get_current_season())
            players = mp_svc.get_mispriced_players(current_gw, get_current_season(), limit=15)
        except Exception:
            logger.warning("mispriced players fetch failed", exc_info=True)
            players = []
    else:
        cache_key = f'top_players_30_{position}'
        players = cached_data(cache_key, lambda: service.get_top_points(30, position=pos_arg))
        try:
            from services.mispricing import get_mispricing_service
            current_gw = cached_data('current_gw', lambda: service.get_current_gameweek())
            mispriced_player_ids = get_mispricing_service().get_mispriced_player_ids(current_gw, get_current_season())
        except Exception:
            logger.warning("mispriced player ids fetch failed", exc_info=True)

    # Build player data with fixtures + predictions
    name_to_id = get_player_id_map()
    watchlist = session.get('watchlist', [])

    for player in players:
        team_name = player.get('team', '')
        player['fixtures'] = team_fixtures_map.get(team_name, [])
        games = player.get('games', 1)
        player['form'] = round(player['total_points'] / games, 1) if games > 0 else 0
        ppg = player['form']
        predicted_total = 0
        predictions_breakdown = []
        for fix in player['fixtures'][:5]:
            fdr = fix.get('difficulty', 3)
            gw_pred = round(ppg * get_fdr_multiplier(fdr), 1)
            predicted_total += gw_pred
            predictions_breakdown.append({
                'gameweek': fix.get('gameweek'),
                'opponent': fix.get('opponent'),
                'venue': fix.get('venue'),
                'difficulty': fdr,
                'predicted': gw_pred,
            })
        player['predicted_pts'] = round(predicted_total, 1) if player['fixtures'] else None
        player['predictions'] = predictions_breakdown
        player_name = player.get('player_name', '').lower()
        player['player_id'] = name_to_id.get(player_name)
        player['in_watchlist'] = player.get('player_id') in watchlist

    # Sort
    if sort_by == 'predicted':
        players = sorted(players, key=lambda p: p.get('predicted_pts') or 0, reverse=True)
    elif sort_by == 'ownership':
        players = sorted(players, key=lambda p: float(p.get('ownership') or 0), reverse=True)
    else:
        players = sorted(players, key=lambda p: float(p.get('form') or 0), reverse=True)

    return render_template(
        'partials/transfer_results.html',
        players=players[:15],
        sort_by=sort_by,
        position_filter=position,
        dgw_teams=dgw_teams,
        mispriced_player_ids=mispriced_player_ids,
    )
