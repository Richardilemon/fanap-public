import os
import logging
import psycopg2
from flask import Blueprint, render_template, request, session, redirect, url_for
from services.press_conferences import get_press_conference_service
from services.subscription_service import premium_required
from scripts.utils.infer_season import infer_season

logger = logging.getLogger(__name__)

press_conferences_bp = Blueprint('press_conferences', __name__)


def _get_current_gw(season):
    try:
        conn = psycopg2.connect(os.getenv('DATABASE_URL'), sslmode='require')
        cur = conn.cursor()
        cur.execute("""
            SELECT MAX(gameweek) FROM press_conference_signals WHERE season = %s
        """, (season,))
        row = cur.fetchone()
        conn.close()
        return row[0] if row and row[0] else 30
    except Exception:
        logger.warning("current GW lookup failed for press conferences; defaulting to 30", exc_info=True)
        return 30


def _get_active_player_names() -> list:
    """
    Return sorted list of lowercased web_names for FPL players with >= 450 minutes.
    Falls back to empty list on any error (filter toggle will show all in that case).
    """
    try:
        from scripts.fpl_api_client import FPLAPIClient
        bootstrap = FPLAPIClient()._make_request('bootstrap-static') or {}
        return sorted(
            e['web_name'].lower()
            for e in bootstrap.get('elements', [])
            if (e.get('minutes') or 0) >= 450
        )
    except Exception:
        logger.warning("active player names fetch failed; filter shows all", exc_info=True)
        return []


@press_conferences_bp.route('/press-conferences')
@premium_required(allow_gw_pass=False)
def press_conferences():
    season = infer_season()
    current_gw = _get_current_gw(season)

    # Allow browsing past GWs via ?gw=
    try:
        gw = int(request.args.get('gw', current_gw))
    except (TypeError, ValueError):
        gw = current_gw

    pc_service = get_press_conference_service()
    raw = pc_service.get_signals(gw, season, min_confidence=0.0)

    # Build full signal list — all filtering happens client-side
    signals = [
        {
            'player_name': player_name,
            'signal': info['signal'],
            'confidence': info['confidence'],
            'quote': info.get('quote') or '',
        }
        for player_name, info in raw.items()
    ]

    # Sort: highest confidence first (initial render order)
    signals.sort(key=lambda s: s['confidence'], reverse=True)

    # Active player names for client-side filtering
    active_player_names = _get_active_player_names()

    # Source breakdown for the header
    source_counts = {}
    try:
        conn = psycopg2.connect(os.getenv('DATABASE_URL'), sslmode='require')
        cur = conn.cursor()
        cur.execute("""
            SELECT source, count(*)
            FROM press_conference_signals
            WHERE season = %s AND gameweek = %s
            GROUP BY source ORDER BY source
        """, (season, gw))
        source_counts = {row[0]: row[1] for row in cur.fetchall()}
        conn.close()
    except Exception:
        logger.warning("press-conference source counts failed", exc_info=True)

    return render_template(
        'press_conferences.html',
        active_page='press_conferences',
        signals=signals,
        active_player_names=active_player_names,
        gameweek=gw,
        current_gameweek=current_gw,
        season=season,
        source_counts=source_counts,
    )
