"""
Public, logged-out GW1 squad builder — a pre-season acquisition front door.
Optimises a £100.0m squad on the prediction model's points (services.squad_optimizer)
and offers a shareable squad card. No auth, no premium gating.
"""
import logging

from flask import Blueprint, render_template, request, url_for

logger = logging.getLogger(__name__)

squad_builder_bp = Blueprint('squad_builder', __name__)


@squad_builder_bp.route('/gw1-squad')
def gw1_squad():
    mode = request.args.get('mode', 'template')
    if mode not in ('template', 'differential'):
        mode = 'template'

    squad = None
    offseason = False
    image_url = share_url = None
    try:
        from scripts.fpl_api_client import FPLAPIClient
        from services.fpl_data import get_fpl_service
        from services.season import is_offseason
        from services.squad_optimizer import build_player_pool, optimise_gw1_squad

        bootstrap = FPLAPIClient().get_bootstrap_static() or {}
        offseason = is_offseason(bootstrap)
        fdr_matrix = None
        try:
            fdr_matrix = get_fpl_service().get_fixture_difficulty_matrix(5)
        except Exception:
            logger.warning("FDR matrix unavailable for squad builder", exc_info=True)

        pool = build_player_pool(bootstrap, fdr_matrix)
        squad = optimise_gw1_squad(pool, budget=100.0, mode=mode)

        if squad:
            from services.share_cards import sign_payload
            card = {k: squad[k] for k in
                    ('formation', 'total_xp', 'total_cost', 'mode', 'captain_name', 'avg_ownership')}
            token = sign_payload(card)
            image_url = url_for('share.card_png', ctype='squad', t=token, _external=True)
            share_url = url_for('share.share_page', ctype='squad', t=token, _external=True)
    except Exception:
        logger.exception('GW1 squad build failed')

    return render_template(
        'squad_builder.html',
        squad=squad,
        mode=mode,
        offseason=offseason,
        image_url=image_url,
        share_url=share_url,
        active_page='gw1_squad',
    )
