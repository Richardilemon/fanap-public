"""
GW Recap routes — post-gameweek captain and kneejerk verdict display.
"""
import json
import glob
import os
import logging
from flask import Blueprint, render_template, request

logger = logging.getLogger(__name__)

recap_bp = Blueprint('recap', __name__)

_DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'data')


def _available_postgw_gws():
    """Return sorted list of GW numbers that have postgw JSON files."""
    pattern = os.path.join(_DATA_DIR, 'gw*_postgw.json')
    gws = []
    for path in glob.glob(pattern):
        basename = os.path.basename(path)
        try:
            gw_num = int(basename.replace('gw', '').replace('_postgw.json', ''))
            gws.append(gw_num)
        except ValueError:
            pass
    return sorted(gws)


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

    # Clamp to available range
    if gw not in available_gws:
        gw = available_gws[-1]

    path = os.path.join(_DATA_DIR, f'gw{gw}_postgw.json')
    data = None
    try:
        with open(path) as f:
            raw = json.load(f)
        captain_results = raw.get('captain_results', [])
        kneejerk_sells = raw.get('kneejerk_results', {}).get('kneejerk_sells', [])
        data = {
            'gameweek': raw.get('gameweek', gw),
            'generated_at': raw.get('generated_at'),
            'captain_results': captain_results,
            'kneejerk_sells': kneejerk_sells,
        }
    except Exception as e:
        logger.warning(f"[RECAP] Could not load {path}: {e}")

    idx = available_gws.index(gw)
    prev_gw = available_gws[idx - 1] if idx > 0 else None
    next_gw = available_gws[idx + 1] if idx < len(available_gws) - 1 else None

    return render_template('gw_recap.html', data=data, gw=gw,
                           available_gws=available_gws,
                           prev_gw=prev_gw, next_gw=next_gw,
                           active_page='gw_recap')
