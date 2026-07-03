"""
Share-card endpoints — mint a signed card token, render it to PNG, and serve a
crawler-friendly OG/Twitter share page.

Gating-safe: /share/mint runs in the owner's session and signs the *display
payload* into the token, so the public /card and /s endpoints only decode + draw
(never re-compute from attacker input). No premium analytics are exposed for
arbitrary inputs, and no gating logic is changed.
"""
import logging

from flask import (Blueprint, Response, abort, jsonify, render_template,
                   request, session, url_for)

from services.season import get_current_season
from services.share_cards import build_svg, load_token, render_png, sign_payload

logger = logging.getLogger(__name__)

share_bp = Blueprint('share', __name__)

# Title / description per card type for the OG share page + prefilled tweet.
_SHARE_META = {
    'fanap-score': ("My FANAP Score", "I graded my FPL squad on Fanap — here's my score."),
    'dna': ("My Manager DNA", "Fanap read my FPL decision-making style. Here's my Manager DNA."),
    'captain': ("Captain Pick", "Fanap ran 10,000 simulations on my captain call."),
    'decision-quality': ("My Decision Quality", "Fanap grades my transfers on process, not luck."),
    'squad': ("My GW1 Squad", "I built my optimal £100m GW1 squad on Fanap — build yours free."),
}


def _build_payload(ctype: str):
    """Compute the authoritative display payload for the current session.
    Returns (payload | None). None means 'not available for this user'."""
    if ctype == 'fanap-score':
        team_id = session.get('fpl_team_id')
        if not team_id:
            return None
        from services.team_scoring import get_team_scoring_service
        r = get_team_scoring_service().compute_fanap_team_score(team_id=team_id, horizon_gws=5)
        return {
            'score': r.score, 'grade': r.grade,
            'xp_per_gw': r.squad_strength.xp_per_gw,
            'num_premiums': r.structure.num_premiums,
            'differential_count': r.risk.differential_count,
            'free_transfers': r.optionality.free_transfers,
        }

    if ctype in ('dna', 'decision-quality'):
        user_id = session.get('user_id')
        if not user_id:
            return None
        from services.manager_dna import get_archetype_display, get_dna_service
        profile = get_dna_service().get_profile(user_id) or {}
        if not profile.get('manager_archetype'):
            return None
        disp = get_archetype_display(profile['manager_archetype'])
        if ctype == 'dna':
            return {
                'archetype_name': disp['name'], 'tagline': disp['tagline'],
                'confidence': float(profile.get('confidence_score') or 0),
                'patience_class': profile.get('patience_class') or '—',
                'quick_sells_pct': float(profile.get('quick_sells_pct') or 0),
            }
        # decision-quality
        from services.decision_quality import get_decision_quality_service
        dqa = get_decision_quality_service().compute_decision_quality_average(
            user_id, get_current_season()) or {}
        return {
            'avg_score': dqa.get('avg_score', 0),
            'total_decisions': dqa.get('total_decisions', 0),
            'patience_class': profile.get('patience_class') or '—',
            'quick_sells_pct': float(profile.get('quick_sells_pct') or 0),
        }

    if ctype == 'captain':
        p1 = request.args.get('p1', type=int)
        p2 = request.args.get('p2', type=int)
        if not p1 or not p2:
            return None
        from scripts.fpl_api_client import FPLAPIClient
        from services.monte_carlo import simulate_captain_choice
        from services.player_probability import get_player_distribution
        da, db = get_player_distribution(p1), get_player_distribution(p2)
        if not da or not db:
            return None
        sim = simulate_captain_choice(da, db, n_sims=10_000)
        names = {}
        try:
            bs = FPLAPIClient().get_bootstrap_static() or {}
            names = {p['id']: p.get('web_name', str(p['id'])) for p in bs.get('elements', [])}
        except Exception:
            logger.warning("bootstrap name lookup failed for captain-duel card", exc_info=True)
        a_name, b_name = names.get(p1, str(p1)), names.get(p2, str(p2))
        a_win, b_win = sim['p_a_wins'] * 100, sim['p_b_wins'] * 100
        a_is_winner = a_win >= b_win
        return {
            'a_name': a_name, 'b_name': b_name,
            'a_win_pct': a_win, 'b_win_pct': b_win,
            'winner_name': a_name if a_is_winner else b_name,
            'winner_win_pct': max(a_win, b_win),
            'winner_exp_pts': sim['mean_a_as_captain'] if a_is_winner else sim['mean_b_as_captain'],
            'winner_haul': sim['p_a_haul'] if a_is_winner else sim['p_b_haul'],
        }

    return None


@share_bp.route('/share/mint')
def mint():
    """Owner-scoped: build the card payload, sign it, return image + share URLs.
    GET (idempotent, no state change) so it needs no CSRF token."""
    ctype = request.args.get('type', '')
    if ctype not in _SHARE_META:
        return jsonify({'error': 'unknown card type'}), 400
    try:
        payload = _build_payload(ctype)
    except Exception as e:
        logger.error(f"[share] mint {ctype} failed: {e}", exc_info=True)
        return jsonify({'error': 'could not build card'}), 500
    if payload is None:
        return jsonify({'error': 'card not available for this account yet'}), 404

    token = sign_payload(payload)
    return jsonify({
        'image_url': url_for('share.card_png', ctype=ctype, t=token, _external=True),
        'share_url': url_for('share.share_page', ctype=ctype, t=token, _external=True),
    })


@share_bp.route('/card/<ctype>.png')
def card_png(ctype):
    """Public: render the signed card to PNG."""
    if ctype not in _SHARE_META:
        abort(404)
    payload = load_token(request.args.get('t', ''))
    if payload is None:
        abort(404)
    try:
        png = render_png(build_svg(ctype, payload))
    except Exception as e:
        logger.error(f"[share] render {ctype} failed: {e}", exc_info=True)
        abort(500)
    resp = Response(png, mimetype='image/png')
    resp.headers['Cache-Control'] = 'public, max-age=86400'
    return resp


@share_bp.route('/s/<ctype>')
def share_page(ctype):
    """Public: crawler-friendly OG/Twitter unfurl page for a card."""
    if ctype not in _SHARE_META:
        abort(404)
    token = request.args.get('t', '')
    if load_token(token) is None:
        abort(404)
    title, description = _SHARE_META[ctype]
    # Squad cards drive viewers into the builder itself; others to the homepage.
    if ctype == 'squad':
        cta_url, cta_label = url_for('squad_builder.gw1_squad', _external=True), 'Build your GW1 squad free'
    else:
        cta_url, cta_label = 'https://fanap.sbs', 'Try Fanap free'
    return render_template(
        'share/card_page.html',
        title=title,
        description=description,
        image_url=url_for('share.card_png', ctype=ctype, t=token, _external=True),
        page_url=url_for('share.share_page', ctype=ctype, t=token, _external=True),
        cta_url=cta_url,
        cta_label=cta_label,
    )
