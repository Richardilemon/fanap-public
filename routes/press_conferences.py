import os
import psycopg2
from flask import Blueprint, render_template, request, session, redirect, url_for
from services.press_conferences import get_press_conference_service
from scripts.utils.infer_season import infer_season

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
        return 30


@press_conferences_bp.route('/press-conferences')
def press_conferences():
    if not session.get('is_admin'):
        return redirect(url_for('index'))
    season = infer_season()
    current_gw = _get_current_gw(season)

    # Allow browsing past GWs via ?gw=
    try:
        gw = int(request.args.get('gw', current_gw))
    except (TypeError, ValueError):
        gw = current_gw

    signal_filter = request.args.get('signal', 'all')

    pc_service = get_press_conference_service()
    raw = pc_service.get_signals(gw, season, min_confidence=0.0)

    # Convert to list and attach player_name
    signals = []
    for player_name, info in raw.items():
        row = {
            'player_name': player_name,
            'signal': info['signal'],
            'confidence': info['confidence'],
            'quote': info.get('quote') or '',
        }
        signals.append(row)

    # Filter by signal type
    if signal_filter != 'all':
        signals = [s for s in signals if s['signal'] == signal_filter]

    # Sort: highest confidence first
    signals.sort(key=lambda s: s['confidence'], reverse=True)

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
        pass

    return render_template(
        'press_conferences.html',
        active_page='press_conferences',
        signals=signals,
        signal_filter=signal_filter,
        gameweek=gw,
        current_gameweek=current_gw,
        season=season,
        source_counts=source_counts,
    )
