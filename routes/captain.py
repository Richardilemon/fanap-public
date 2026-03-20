"""
Captain Compare routes — Monte Carlo simulation for captain decisions.
"""
import logging
from flask import Blueprint, render_template, request, jsonify, session
from services.fpl_data import get_fpl_service

logger = logging.getLogger(__name__)

captain_bp = Blueprint('captain', __name__)


@captain_bp.route('/captain-compare')
def captain_compare():
    service = get_fpl_service()
    try:
        from scripts.fpl_api_client import FPLAPIClient
        client = FPLAPIClient()
        bootstrap = client.get_bootstrap_static()
        top_candidates = []
        if bootstrap:
            players = bootstrap.get('elements', [])
            teams_map = {t['id']: t for t in bootstrap.get('teams', [])}
            sorted_players = sorted(players, key=lambda x: float(x.get('form', 0) or 0), reverse=True)
            for p in sorted_players[:10]:
                team = teams_map.get(p.get('team'), {})
                top_candidates.append({
                    'id': p['id'],
                    'name': p.get('web_name'),
                    'team': team.get('short_name', '???'),
                    'form': p.get('form', '0.0'),
                    'total_points': p.get('total_points', 0),
                })
    except Exception as e:
        logger.warning(f"[captain] Error fetching candidates: {e}")
        top_candidates = []

    return render_template(
        'captain.html',
        top_candidates=top_candidates,
        active_page='captain',
    )


@captain_bp.route('/api/players/search')
def players_search():
    q = (request.args.get('q', '') or '').strip().lower()
    if len(q) < 2:
        return jsonify([])
    try:
        from scripts.fpl_api_client import FPLAPIClient
        bootstrap = FPLAPIClient().get_bootstrap_static()
        if not bootstrap:
            return jsonify([])
        teams_map = {t['id']: t for t in bootstrap.get('teams', [])}
        results = []
        for p in bootstrap.get('elements', []):
            web_name = (p.get('web_name') or '').lower()
            full_name = f"{p.get('first_name', '')} {p.get('second_name', '')}".lower()
            if q in web_name or q in full_name:
                team = teams_map.get(p.get('team'), {})
                results.append({
                    'id': p['id'],
                    'name': p.get('web_name'),
                    'team': team.get('short_name', '???'),
                    'form': p.get('form', '0.0'),
                })
                if len(results) >= 10:
                    break
        return jsonify(results)
    except Exception as e:
        logger.warning(f"[captain] Player search error: {e}")
        return jsonify([])


@captain_bp.route('/api/captain-compare')
def captain_compare_api():
    p1 = request.args.get('p1', type=int)
    p2 = request.args.get('p2', type=int)
    if not p1 or not p2:
        return jsonify({'error': 'p1 and p2 player IDs required'}), 400

    try:
        from services.player_probability import get_player_distribution
        from services.monte_carlo import simulate_captain_choice
        from scripts.fpl_api_client import FPLAPIClient

        dist_a = get_player_distribution(p1)
        dist_b = get_player_distribution(p2)

        if not dist_a or not dist_b:
            return jsonify({'error': 'Insufficient historical data for one or both players'}), 422

        result = simulate_captain_choice(dist_a, dist_b, n_sims=10_000)

        # Enrich with player names
        try:
            client = FPLAPIClient()
            bootstrap = client.get_bootstrap_static()
            if bootstrap:
                pmap = {p['id']: p.get('web_name', str(p['id'])) for p in bootstrap.get('elements', [])}
                result['p1_name'] = pmap.get(p1, str(p1))
                result['p2_name'] = pmap.get(p2, str(p2))
        except Exception:
            result['p1_name'] = str(p1)
            result['p2_name'] = str(p2)

        return jsonify(result)
    except Exception as e:
        logger.error(f"[captain] Simulation error: {e}", exc_info=True)
        return jsonify({'error': str(e)}), 500
