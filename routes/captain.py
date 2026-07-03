"""
Captain Compare routes — Monte Carlo simulation for captain decisions.

Also hosts /api/captain-rankings (Wave 1b) which uses the new
captain_score service to rank candidates by adjusted_mean. Shadow-mode
defaults to true until live data validates the adjusted score against
actual points.
"""
import logging
from flask import Blueprint, render_template, request, jsonify, session
from services.fpl_data import get_fpl_service
from services.season import get_current_season

logger = logging.getLogger(__name__)

captain_bp = Blueprint('captain', __name__)

# Wave 2 v1 — flipped to False after the 2025-26 historical backtest showed
# CORR(adjusted, total_points) > CORR(empirical, total_points) in 13/17 GWs
# (delta +0.011, validator verdict FLIP). Empirical baseline used the as-of
# fix so this comparison is honest (no future leak). Re-flip to True if
# live 2026-27 data later contradicts the historical signal.
CAPTAIN_SCORE_SHADOW_MODE = False

# Default candidate-pool size before scoring. Big enough to surface
# differentials, small enough to keep request latency bounded (each score()
# call hits the DB for press_conf + penalty_taker + a shadow log insert).
DEFAULT_CANDIDATE_POOL_SIZE = 30


@captain_bp.route('/captain-compare')
def captain_compare():
    service = get_fpl_service()
    teams_by_id = {}
    bootstrap = None
    try:
        from scripts.fpl_api_client import FPLAPIClient
        client = FPLAPIClient()
        bootstrap = client.get_bootstrap_static()
        top_candidates = []
        if bootstrap:
            players = bootstrap.get('elements', [])
            teams_map = {t['id']: t for t in bootstrap.get('teams', [])}
            # player_id -> team short name, for enriching model rankings below
            teams_by_id = {p['id']: teams_map.get(p.get('team'), {}).get('short_name', '???')
                           for p in players}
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

    # Wave 1b — surface the model's adjusted captain ranking (penalty-taker,
    # press-conf, fixture FDR, DGW, rotation signals on top of the empirical
    # distribution). Mirrors /api/captain-rankings; computed server-side so the
    # shortlist renders on page load.
    ranked_candidates = []
    try:
        from services.captain_score import get_captain_score_service

        gw = service.get_current_gameweek() or 1
        season = get_current_season()
        elements = (bootstrap or {}).get('elements', [])
        scope = [e for e in elements if e.get('element_type') in (3, 4)]
        scope.sort(key=lambda e: float(e.get('form') or 0), reverse=True)
        candidate_ids = [e['id'] for e in scope[:DEFAULT_CANDIDATE_POOL_SIZE]]

        scored = get_captain_score_service().rank_candidates(
            candidate_ids, gw=gw, season=season, sort_by='adjusted_mean'
        )
        for s in scored[:8]:
            d = s.to_dict()
            d['team'] = teams_by_id.get(d.get('player_id'), '???')
            ranked_candidates.append(d)
    except Exception as e:
        logger.warning(f"[captain] Error building model rankings: {e}")
        ranked_candidates = []

    return render_template(
        'captain.html',
        top_candidates=top_candidates,
        ranked_candidates=ranked_candidates,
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


@captain_bp.route('/api/captain-rankings')
def captain_rankings_api():
    """
    Wave 1b — rank MID + FWD candidates by adjusted_mean (or adjusted_ceiling).

    Query params:
      gw         int    Target gameweek. Defaults to current.
      season     str    Season string. Defaults to the current season.
      limit      int    Max candidates returned. Default 10, max 50.
      pool       int    Candidate pool size (top-N by FPL form) to score.
                        Default 30, max 100.
      min_xp     float  Filter scored candidates to empirical mean >= this.
      sort_by    str    'adjusted_mean' (default), 'adjusted_ceiling',
                        or 'adjusted_floor'.

    Response:
      {
        "gameweek": int,
        "season": str,
        "shadow_mode": bool,
        "candidates": [CaptainScore.to_dict(), ...]
      }
    """
    try:
        from services.captain_score import get_captain_score_service

        season = request.args.get('season') or get_current_season()
        try:
            gw = int(request.args.get('gw') or 0)
        except ValueError:
            gw = 0
        if gw <= 0:
            fpl_svc = get_fpl_service()
            gw = fpl_svc.get_current_gameweek() or 1

        try:
            limit = max(1, min(50, int(request.args.get('limit') or 10)))
        except ValueError:
            limit = 10
        try:
            pool = max(limit, min(100, int(request.args.get('pool') or DEFAULT_CANDIDATE_POOL_SIZE)))
        except ValueError:
            pool = DEFAULT_CANDIDATE_POOL_SIZE
        try:
            min_xp = float(request.args.get('min_xp') or 0.0)
        except ValueError:
            min_xp = 0.0
        sort_by = request.args.get('sort_by') or 'adjusted_mean'

        # Build candidate pool: top-N MID + FWD by FPL form.
        # Using FPL form (rolling weighted points per game) is a cheap, sane
        # starting universe. Future: feed in user's squad, top owned, etc.
        from scripts.fpl_api_client import FPLAPIClient
        bootstrap = FPLAPIClient().get_bootstrap_static() or {}
        elements = bootstrap.get('elements', [])
        scope = [e for e in elements if e.get('element_type') in (3, 4)]
        scope.sort(key=lambda e: float(e.get('form') or 0), reverse=True)
        candidate_ids = [e['id'] for e in scope[:pool]]

        svc = get_captain_score_service()
        scored = svc.rank_candidates(candidate_ids, gw=gw, season=season, sort_by=sort_by)

        if min_xp > 0:
            scored = [s for s in scored if (s.empirical or {}).get('mean', 0) >= min_xp]

        return jsonify({
            'gameweek': gw,
            'season': season,
            'shadow_mode': CAPTAIN_SCORE_SHADOW_MODE,
            'candidates': [s.to_dict() for s in scored[:limit]],
        })
    except Exception:
        import uuid
        ref = uuid.uuid4().hex[:8]
        logger.exception('[captain] rankings error (ref %s)', ref)
        return jsonify({'error': f'Internal error (ref {ref})'}), 500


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
    except Exception:
        import uuid
        ref = uuid.uuid4().hex[:8]
        logger.exception('[captain] simulation error (ref %s)', ref)
        return jsonify({'error': f'Internal error (ref {ref})'}), 500
