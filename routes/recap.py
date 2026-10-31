"""
GW Recap routes — post-gameweek captain and kneejerk verdict display.
Data is stored in the gw_recap DB table (populated by intel/pipeline.py --post).
Personal recap layer fetches live squad data from the FPL API per request.
"""
import logging
from flask import Blueprint, render_template, request, session

from services.db import execute

logger = logging.getLogger(__name__)

recap_bp = Blueprint('recap', __name__)

POSITION_MAP = {1: 'GK', 2: 'DEF', 3: 'MID', 4: 'FWD'}


def _get_personal_recap(team_id: int, gw: int, user_id: int = None,
                        captain_results: list = None, season: str = None) -> dict:
    """
    Assemble personalised GW recap data for a connected user.
    Returns a dict ready for the template, or raises on failure (caller catches).
    `season` scopes the prediction lookups — FPL recycles player_id each season,
    so a season-blind join would match the wrong player once 2+ seasons exist.
    """
    from scripts.fpl_api_client import FPLAPIClient
    from scripts.utils.infer_season import infer_season

    if season is None:
        season = infer_season()

    client = FPLAPIClient()

    # --- Picks + entry history ---
    picks_data = client.get_team_picks(team_id, gw)
    if not picks_data:
        raise ValueError(f"No picks data for team {team_id} GW {gw}")

    picks = picks_data.get('picks', [])
    entry_history = picks_data.get('entry_history', {})
    active_chip = picks_data.get('active_chip')

    # --- Bootstrap element lookup (cached) ---
    bootstrap = client._make_request('bootstrap-static') or {}
    element_lookup = {
        e['id']: {
            'web_name': e.get('web_name', ''),
            'position': POSITION_MAP.get(e.get('element_type'), ''),
            'team_id': e.get('team'),
        }
        for e in bootstrap.get('elements', [])
    }

    # --- Live points keyed by element ID ---
    live = client.get_gw_live(gw)

    # --- Prediction snapshots for this GW ---
    element_ids = [p['element'] for p in picks]
    snap_rows = execute(
        "SELECT player_id, predicted_points FROM prediction_snapshots "
        "WHERE season = %s AND gameweek = %s AND player_id = ANY(%s) "
        "AND prediction_method = 'ppg_x_fdr'",
        (season, gw, element_ids)
    )
    predictions = {r['player_id']: r['predicted_points'] for r in snap_rows}

    # --- Build player rows ---
    squad = []
    for pick in picks:
        eid = pick['element']
        info = element_lookup.get(eid, {})
        is_captain = pick.get('is_captain', False)
        is_vice = pick.get('is_vice_captain', False)
        multiplier = pick.get('multiplier', 1)
        live_stats = live.get(eid, {})
        actual_raw = live_stats.get('total_points', 0)
        actual_pts = actual_raw * multiplier  # doubled for captain
        predicted = predictions.get(eid)
        delta = round(actual_raw - predicted, 1) if predicted is not None else None

        squad.append({
            'element': eid,
            'web_name': info.get('web_name', f'Player {eid}'),
            'position': info.get('position', ''),
            'is_captain': is_captain,
            'is_vice_captain': is_vice,
            'multiplier': multiplier,
            'actual_raw': actual_raw,
            'actual_pts': actual_pts,
            'predicted': predicted,
            'delta': delta,
            'on_bench': pick.get('position', 0) > 11,
        })

    # --- Captain verdict ---
    # "Fanap's pick" = the #1 of the captain model (gw_recap.captain_results,
    # ranked by captain_score), so the header agrees with the Captain Verdicts
    # panel on the same page. This is the captaincy model, NOT the raw PPG×FDR
    # projection in prediction_snapshots (which still powers per-player
    # projections, squad MAE, and the prediction feedback loop).
    captain_verdict = None
    captain_pick = next((p for p in squad if p['is_captain']), None)
    if captain_pick and captain_results:
        top = captain_results[0]  # highest captain_score
        top_id = top.get('id')
        top_actual = top.get('actual_points')
        if top_actual is None:
            top_actual = live.get(top_id, {}).get('total_points', 0)
        captain_verdict = {
            'user_captain_name': captain_pick['web_name'],
            'user_captain_pts': captain_pick['actual_raw'],
            'fanap_pick_id': top_id,
            'fanap_pick_name': top.get('name'),
            'fanap_pick_score': top.get('captain_score'),
            'fanap_pick_actual': top_actual,
            'matched': captain_pick['element'] == top_id,
            'diff': captain_pick['actual_raw'] - top_actual,
        }

    # --- Transfer outcomes ---
    transfers = []
    if user_id:
        tdq_rows = execute(
            "SELECT player_in_name, player_out_name, player_in_points_scored, "
            "player_out_points_scored, outcome_label, decision_label "
            "FROM transfer_decision_quality WHERE user_id = %s AND gameweek = %s",
            (user_id, gw)
        )
        for row in tdq_rows:
            pts_in = row['player_in_points_scored'] or 0
            pts_out = row['player_out_points_scored'] or 0
            transfers.append({
                'player_in': row['player_in_name'],
                'player_out': row['player_out_name'],
                'pts_in': pts_in,
                'pts_out': pts_out,
                'net': pts_in - pts_out,
                'outcome_label': row['outcome_label'],
                'decision_label': row['decision_label'],
            })

    hit_cost = entry_history.get('event_transfers_cost', 0)

    # --- Per-squad MAE (starting XI only) ---
    squad_mae = None
    xi_with_preds = [p for p in squad if not p['on_bench'] and p['predicted'] is not None]
    if xi_with_preds:
        mae = sum(abs(p['actual_raw'] - p['predicted']) for p in xi_with_preds) / len(xi_with_preds)
        squad_mae = round(mae, 2)

    # --- Season MAE from prediction_accuracy ---
    season_mae_rows = execute(
        "SELECT ROUND(AVG(absolute_error)::numeric, 2) as mae FROM prediction_accuracy WHERE season = %s",
        (season,)
    )
    season_mae = float(season_mae_rows[0]['mae']) if season_mae_rows and season_mae_rows[0]['mae'] else None

    return {
        'gw_points': entry_history.get('points', 0),
        'total_points': entry_history.get('total_points', 0),
        'rank': entry_history.get('overall_rank'),
        'rank_sort': entry_history.get('rank_sort'),
        'gw_rank': entry_history.get('rank'),
        'active_chip': active_chip,
        'hit_cost': hit_cost,
        'squad': squad,
        'captain_verdict': captain_verdict,
        'transfers': transfers,
        'squad_mae': squad_mae,
        'season_mae': season_mae,
        'has_predictions': bool(predictions),
    }


def _available_postgw_gws(season: str):
    """Return sorted list of GW numbers that have recap rows for this season."""
    try:
        rows = execute(
            "SELECT gameweek FROM gw_recap WHERE season = %s ORDER BY gameweek",
            (season,)
        )
        return [r['gameweek'] for r in rows]
    except Exception as e:
        logger.warning(f"[RECAP] Could not query available GWs: {e}")
        return []


@recap_bp.route('/gw-recap')
def gw_recap():
    from scripts.utils.infer_season import infer_season
    season = infer_season()
    available_gws = _available_postgw_gws(season)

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
            WHERE season = %s AND gameweek = %s
            """,
            (season, gw)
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

    # Personalised layer — requires connected FPL team
    personal = None
    team_id = session.get('fpl_team_id')
    user_id = session.get('user_id')
    if team_id:
        try:
            captain_results = data['captain_results'] if data else []
            personal = _get_personal_recap(int(team_id), gw, user_id=user_id,
                                           captain_results=captain_results,
                                           season=season)
        except Exception as e:
            logger.warning(f"[RECAP] Could not load personal recap for team {team_id} GW{gw}: {e}")

    return render_template('gw_recap.html', data=data, gw=gw,
                           available_gws=available_gws,
                           prev_gw=prev_gw, next_gw=next_gw,
                           personal=personal,
                           active_page='gw_recap')
