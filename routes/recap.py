"""
GW Recap routes — post-gameweek captain and kneejerk verdict display.
Data is stored in the gw_recap DB table (populated by intel/pipeline.py --post).
"""
import logging
from flask import Blueprint, render_template, request

from services.db import execute

logger = logging.getLogger(__name__)

recap_bp = Blueprint('recap', __name__)


def _available_postgw_gws():
    """Return sorted list of GW numbers that have recap rows in the DB."""
    try:
        rows = execute("SELECT gameweek FROM gw_recap ORDER BY gameweek")
        return [r['gameweek'] for r in rows]
    except Exception as e:
        logger.warning(f"[RECAP] Could not query available GWs: {e}")
        return []


@recap_bp.route('/gw-recap')
def gw_recap():
    available_gws = _available_postgw_gws()

    if not available_gws:
        return render_template('gw_recap.html', data=None, gw=None,
                               available_gws=[], prev_gw=None, next_gw=None,
                               active_page='gw_recap')

    # Default to latest available GW
    try:
        gw = int(request.args.get('gw', available_gws[-1]))
    except (ValueError, TypeError):
        gw = available_gws[-1]

    if gw not in available_gws:
        gw = available_gws[-1]

    data = None
    try:
        rows = execute(
            """
            SELECT gameweek, generated_at, captain_results, kneejerk_sells,
                   mispricing_results, tweet_summaries
            FROM gw_recap
            WHERE gameweek = %s
            """,
            (gw,)
        )
        if rows:
            row = rows[0]
            data = {
                'gameweek':          row['gameweek'],
                'generated_at':      row['generated_at'].isoformat() if row['generated_at'] else None,
                'captain_results':   row['captain_results'] or [],
                'kneejerk_sells':    row['kneejerk_sells'] or [],
                'mispricing_results': row['mispricing_results'] or [],
                'tweet_summaries':   row['tweet_summaries'] or [],
            }
    except Exception as e:
        logger.warning(f"[RECAP] Could not load GW{gw} recap: {e}")

    idx = available_gws.index(gw)
    prev_gw = available_gws[idx - 1] if idx > 0 else None
    next_gw = available_gws[idx + 1] if idx < len(available_gws) - 1 else None

    return render_template('gw_recap.html', data=data, gw=gw,
                           available_gws=available_gws,
                           prev_gw=prev_gw, next_gw=next_gw,
                           active_page='gw_recap')
