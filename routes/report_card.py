# routes/report_card.py
"""
Decision report card: grade any FPL Team ID's captain and transfers in
expected points (luck, and You vs fanap). Public, free, behind REPORT_CARD_ENABLED.
Spec: docs/superpowers/specs/2026-10-29-decision-report-card-design.md
"""
import logging
import os

from flask import (Blueprint, Response, abort, redirect, render_template,
                   request, url_for)

from services import rate_limit
from services.report_card_loader import (FPLUnavailable, TeamNotFound,
                                         cached_cards, final_gameweeks,
                                         gameweeks_with_predictions,
                                         get_season_cards)
from services.season import get_current_season
from services.share_cards import build_svg, render_png

logger = logging.getLogger(__name__)

report_card_bp = Blueprint('report_card', __name__)

LOOKUP_LIMITS = [(20, 3600)]
GLOBAL_LOOKUP_LIMITS = [(20, 60)]  # all IPs combined: caps total FPL traffic
MAX_TEAM_ID = 2**31 - 1  # report_cards.team_id is a Postgres INTEGER


def report_card_enabled() -> bool:
    return os.getenv('REPORT_CARD_ENABLED', '').strip().lower() in ('1', 'true', 'yes')


@report_card_bp.before_request
def _gate():
    if not report_card_enabled():
        abort(404)


@report_card_bp.app_context_processor
def _inject_flag():
    return {'report_card_enabled': report_card_enabled()}


def _bootstrap():
    from scripts.fpl_api_client import FPLAPIClient
    return FPLAPIClient().get_bootstrap_static()


def _error(message: str, status: int, retry_after: int = 0):
    resp = render_template('report_card_lookup.html', error=message), status
    if retry_after:
        return (*resp, {'Retry-After': str(retry_after)})
    return resp


@report_card_bp.route('/report-card')
def lookup():
    team_id = request.args.get('team_id', '').strip()
    if team_id:
        if not (team_id.isascii() and team_id.isdigit()
                and 1 <= int(team_id) <= MAX_TEAM_ID):
            return _error('A Team ID is the number in your FPL points-page URL.', 400)
        return redirect(url_for('report_card.card', team_id=int(team_id)))
    return render_template('report_card_lookup.html', error=None)


@report_card_bp.route('/report-card/<int:team_id>')
def card(team_id):
    if not 1 <= team_id <= MAX_TEAM_ID:
        return _error(f"We couldn't find FPL team {team_id}. Check the Team ID.", 404)
    season = get_current_season()
    bootstrap = _bootstrap()
    if not bootstrap:
        return _error("Couldn't reach FPL. Try again shortly.", 503)
    finals = final_gameweeks(bootstrap)
    if not finals:
        return _error('No gameweeks to grade yet. Check back after GW2.', 404)

    uncached = set(finals) - set(cached_cards(team_id, season))
    if uncached:
        uncached &= gameweeks_with_predictions(season, sorted(uncached))
    if uncached:
        allowed, retry = rate_limit.enforce('report_card_lookup', request.remote_addr or 'anon',
                                            LOOKUP_LIMITS)
        if not allowed:
            return _error('Too many new lookups from your network. Try again later.', 429, retry)
        allowed, retry = rate_limit.enforce('report_card_lookup_global', 'all',
                                            GLOBAL_LOOKUP_LIMITS)
        if not allowed:
            return _error("Couldn't reach FPL. Try again shortly.", 503, retry)

    from scripts.fpl_api_client import FPLAPIClient
    try:
        cards = get_season_cards(team_id, season, bootstrap, FPLAPIClient())
    except TeamNotFound:
        return _error(f"We couldn't find FPL team {team_id}. Check the Team ID.", 404)
    except FPLUnavailable:
        logger.warning('report card: FPL unavailable for team %s', team_id, exc_info=True)
        return _error("Couldn't reach FPL. Try again shortly.", 503)

    gw = request.args.get('gw', type=int)
    if gw not in cards:
        gw = max(cards)
    gws = sorted(cards)
    i = gws.index(gw)
    return render_template(
        'report_card.html', team_id=team_id, gw=gw, card=cards[gw],
        strip=[cards[g] for g in gws],
        prev_gw=gws[i - 1] if i > 0 else None,
        next_gw=gws[i + 1] if i + 1 < len(gws) else None,
        image_url=url_for('report_card.card_png', team_id=team_id, gw=gw, _external=True),
        page_url=url_for('report_card.card', team_id=team_id, gw=gw, _external=True),
    )


@report_card_bp.route('/share/report-card/<int:team_id>/<int:gw>.png')
def card_png(team_id, gw):
    if not 1 <= team_id <= MAX_TEAM_ID:
        abort(404)
    payload = cached_cards(team_id, get_current_season()).get(gw)
    if not payload or payload.get('status') != 'graded' or not payload.get('summary'):
        abort(404)
    try:
        png = render_png(build_svg('report-card', payload))
    except Exception:
        logger.error('report card PNG render failed', exc_info=True)
        abort(500)
    resp = Response(png, mimetype='image/png')
    resp.headers['Cache-Control'] = 'public, max-age=86400'
    return resp
