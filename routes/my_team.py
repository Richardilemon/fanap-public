"""
My Team routes - view FPL team by Team ID
"""
from flask import Blueprint, render_template, request, redirect, url_for, session, flash, jsonify, make_response
from services.fpl_data import get_fpl_service
from services.prediction_feedback import get_fdr_multiplier
from services.season import get_current_season, is_offseason
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
import sys
import os
import logging

# Add scripts to path for FPL API client
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from scripts.fpl_api_client import FPLAPIClient, clear_team_cache
from services.subscription_service import premium_required

logger = logging.getLogger(__name__)

my_team_bp = Blueprint('my_team', __name__)

# Shared FPL client (no auth needed for public data)
_fpl_client = None


# ---------------------------------------------------------------------------
# Watchlist identity
#
# The in-session watchlist is a flat list of *current-season* FPL element ids
# (the form every membership check across the app expects). FPL recycles those
# element ids each season, so the DB persists durable records keyed by the
# player's permanent `code` instead — converted at the persist/sync boundary.
# ---------------------------------------------------------------------------

def _watchlist_maps(bootstrap):
    """Return (by_id, by_code) lookups over the bootstrap elements."""
    elements = (bootstrap or {}).get('elements', []) or []
    by_id = {e['id']: e for e in elements if 'id' in e}
    by_code = {e['code']: e for e in elements if 'code' in e}
    return by_id, by_code


def _session_ids_to_records(ids, by_id):
    """Convert current-season element ids to durable {code, name} records."""
    records = []
    for pid in ids or []:
        el = by_id.get(pid)
        if not el:
            continue
        records.append({'code': el['code'], 'name': el.get('web_name', '')})
    return records


def _records_to_session_ids(stored, by_id, by_code):
    """Convert stored watchlist entries to current-season element ids.

    Handles both formats: durable ``{'code': ...}`` records (re-resolved to the
    element holding that permanent code this season) and legacy bare element
    ids (kept only if still present in the current bootstrap). Entries whose
    player is no longer in the bootstrap are dropped; order is preserved and
    duplicates removed.
    """
    ids = []
    for item in stored or []:
        if isinstance(item, dict):
            el = by_code.get(item.get('code'))
            if el:
                ids.append(el['id'])
        else:
            try:
                pid = int(item)
            except (TypeError, ValueError):
                continue
            if pid in by_id:
                ids.append(pid)
    seen, out = set(), []
    for pid in ids:
        if pid not in seen:
            seen.add(pid)
            out.append(pid)
    return out


def _persist_watchlist():
    """Save session watchlist to DB (as durable code-keyed records)."""
    user_id = session.get('user_id')
    if not user_id:
        return
    try:
        from services.manager_dna import get_dna_service
        bootstrap = get_fpl_client().get_bootstrap_static()
        by_id, _ = _watchlist_maps(bootstrap)
        if not by_id:
            # Bootstrap unavailable — don't overwrite the stored watchlist with
            # an empty/partial list we can't resolve.
            return
        records = _session_ids_to_records(session.get('watchlist', []), by_id)
        get_dna_service().save_watchlist(user_id, records)
    except Exception as e:
        logger.error(f"Error persisting watchlist: {e}")


def _sync_watchlist_from_db():
    """On login/connect, merge the stored watchlist into the session.

    Re-resolves durable records to current-season ids and migrates any legacy
    id-only watchlist to the durable format on the way back out.
    """
    user_id = session.get('user_id')
    if not user_id:
        return
    try:
        from services.manager_dna import get_dna_service
        dna_service = get_dna_service()
        bootstrap = get_fpl_client().get_bootstrap_static()
        by_id, by_code = _watchlist_maps(bootstrap)
        if not by_id:
            return  # can't resolve safely without a bootstrap
        db_ids = _records_to_session_ids(dna_service.get_watchlist(user_id), by_id, by_code)
        # Union, preserving order (session first, then DB additions)
        merged = list(session.get('watchlist', []))
        for pid in db_ids:
            if pid not in merged:
                merged.append(pid)
        session['watchlist'] = merged
        session.modified = True
        # Save merged result back in durable record form.
        dna_service.save_watchlist(user_id, _session_ids_to_records(merged, by_id))
    except Exception as e:
        logger.error(f"Error syncing watchlist from DB: {e}")


def get_fpl_client() -> FPLAPIClient:
    """Get shared FPL client"""
    global _fpl_client
    if _fpl_client is None:
        _fpl_client = FPLAPIClient()
    return _fpl_client


def get_authenticated_client() -> FPLAPIClient:
    """Get an authenticated FPL client using the server-side JWT store."""
    ref = session.get('fpl_jwt_ref')
    if not ref:
        return None

    try:
        from services.jwt_store import retrieve
        jwt = retrieve(ref)
        if not jwt:
            session.pop('fpl_jwt_ref', None)
            session.pop('fpl_logged_in', None)
            return None
        client = FPLAPIClient()
        client.jwt_token = jwt
        client.logged_in = True
        return client
    except Exception as e:
        logger.error(f"Error restoring FPL session: {e}")
        session.pop('fpl_jwt_ref', None)
        session.pop('fpl_logged_in', None)
        return None


def _predict_player_pts(player, team_fixtures_map):
    """Predict points for a player based on PPG x FDR multiplier, with DGW bonus and injury penalty."""
    ppg = float(player.get('form', 0) or 0)
    team_short = player['team']
    fixtures = team_fixtures_map.get(team_short, [])

    if fixtures:
        next_gw = fixtures[0].get('gameweek')
        all_next_gw = [f for f in fixtures if f.get('gameweek') == next_gw]
        # Filter out blank gameweek entries — player has no fixture
        next_gw_fixtures = [f for f in all_next_gw if not f.get('is_bgw')]
    else:
        next_gw_fixtures = []

    if next_gw_fixtures:
        player_pred = 0.0
        for fix in next_gw_fixtures:
            fdr = fix.get('difficulty', 3)
            player_pred += ppg * get_fdr_multiplier(fdr)
        # DGW bonus: if 2+ fixtures, apply 1.85x instead of raw sum (diminishing returns)
        if len(next_gw_fixtures) >= 2:
            single_game = ppg * get_fdr_multiplier(next_gw_fixtures[0].get('difficulty', 3))
            player_pred = single_game * 1.85
    else:
        player_pred = 0.0  # BGW or no fixture data — don't select this player

    # Penalize by chance of playing
    chance = player.get('chance_playing')
    if chance is not None and chance < 100:
        player_pred *= chance / 100.0

    return round(player_pred, 2)


def _compute_optimal_lineup(all_squad, current_starting_ids):
    """Compute optimal lineup from 15-man squad.

    Returns dict with: starting, captain, vice_captain, bench, formation, total_predicted, changes
    """
    # Sort by predicted pts descending
    pool = sorted(all_squad, key=lambda p: p['predicted_pts'], reverse=True)

    # Position constraints
    MIN = {'GKP': 1, 'DEF': 3, 'MID': 2, 'FWD': 1}
    MAX = {'GKP': 1, 'DEF': 5, 'MID': 5, 'FWD': 3}

    # Fill mandatory slots first
    starting = []
    remaining = []
    pos_count = {'GKP': 0, 'DEF': 0, 'MID': 0, 'FWD': 0}

    # First pass: pick best player per mandatory position slot
    for pos in ['GKP', 'DEF', 'MID', 'FWD']:
        candidates = [p for p in pool if p['position'] == pos and p not in starting]
        candidates.sort(key=lambda p: p['predicted_pts'], reverse=True)
        for i in range(MIN[pos]):
            if i < len(candidates):
                starting.append(candidates[i])
                pos_count[pos] += 1

    # Second pass: fill 4 flex spots from remaining pool
    used_ids = {p['id'] for p in starting}
    flex_candidates = [p for p in pool if p['id'] not in used_ids]
    flex_candidates.sort(key=lambda p: p['predicted_pts'], reverse=True)

    for player in flex_candidates:
        if len(starting) >= 11:
            break
        pos = player['position']
        if pos_count.get(pos, 0) < MAX.get(pos, 0):
            starting.append(player)
            pos_count[pos] = pos_count.get(pos, 0) + 1

    # Captain = highest predicted, vice = second highest
    starting.sort(key=lambda p: p['predicted_pts'], reverse=True)
    captain = starting[0] if starting else None
    vice_captain = starting[1] if len(starting) > 1 else None

    # Bench = everyone not starting, ordered by predicted pts
    starting_ids = {p['id'] for p in starting}
    bench = [p for p in pool if p['id'] not in starting_ids]
    bench.sort(key=lambda p: p['predicted_pts'], reverse=True)

    # Formation string
    formation = f"{pos_count.get('DEF', 3)}-{pos_count.get('MID', 4)}-{pos_count.get('FWD', 1)}"

    # Total predicted
    total_predicted = round(sum(p['predicted_pts'] for p in starting), 1)
    # Apply captain bonus (double captain pts)
    if captain:
        total_predicted = round(total_predicted + captain['predicted_pts'], 1)

    # Detect changes vs current lineup
    changes = []
    for p in starting:
        if p['id'] not in current_starting_ids:
            changes.append({'player': p['name'], 'type': 'promoted', 'position': p['position']})
    for p in bench:
        if p['id'] in current_starting_ids:
            changes.append({'player': p['name'], 'type': 'benched', 'position': p['position']})

    return {
        'starting': starting,
        'captain': captain,
        'vice_captain': vice_captain,
        'bench': bench,
        'formation': formation,
        'total_predicted': total_predicted,
        'changes': changes,
    }


def _compute_chip_recommendations(chips, all_squad, fdr_matrix, team_fixtures_map):
    """Score each available chip across next 5 GWs and recommend best timing."""
    gameweeks = fdr_matrix.get('gameweeks', [])[:5]
    teams_data = fdr_matrix.get('teams', [])
    squad_teams = list(set(p['team'] for p in all_squad))

    if not gameweeks:
        return chips

    # Build per-GW fixture stats for squad teams
    gw_stats = []
    for gw_idx, gw_num in enumerate(gameweeks):
        dgw_count = 0
        bgw_count = 0
        total_fdr = 0
        fixture_count = 0

        for team_data in teams_data:
            if team_data['short_name'] not in squad_teams:
                continue
            fixtures = team_data.get('fixtures', [])
            gw_fixtures = [f for f in fixtures if f.get('gameweek') == gw_num]
            if len(gw_fixtures) >= 2:
                dgw_count += 1
            elif len(gw_fixtures) == 0:
                bgw_count += 1
            for f in gw_fixtures:
                total_fdr += f.get('difficulty', 3)
                fixture_count += 1

        avg_fdr = total_fdr / fixture_count if fixture_count else 3.0
        gw_stats.append({
            'gw': gw_num,
            'dgw_count': dgw_count,
            'bgw_count': bgw_count,
            'avg_fdr': round(avg_fdr, 2),
            'fixture_count': fixture_count,
        })

    # Score each chip
    recommendations = []
    for chip in chips:
        chip_rec = chip.copy()

        if not chip['available']:
            recommendations.append(chip_rec)
            continue

        name = chip['name']
        best_gw = None
        best_score = -999
        best_reason = ''

        for stats in gw_stats:
            gw = stats['gw']

            if name == 'bboost':
                score = stats['dgw_count'] * 3 + (5 - stats['avg_fdr'])
                reason = f"{stats['dgw_count']} DGW players, avg FDR {stats['avg_fdr']}"
            elif name == '3xc':
                # Find best single player predicted pts for this GW
                max_player_pts = 0
                max_player_name = ''
                for p in all_squad:
                    fixtures = team_fixtures_map.get(p['team'], [])
                    gw_fixes = [f for f in fixtures if f.get('gameweek') == gw]
                    ppg = float(p.get('form', 0) or 0)
                    pred = sum(ppg * get_fdr_multiplier(f.get('difficulty', 3)) for f in gw_fixes) if gw_fixes else ppg
                    if pred > max_player_pts:
                        max_player_pts = pred
                        max_player_name = p['name']
                score = max_player_pts
                reason = f"{max_player_name} predicted {round(max_player_pts, 1)}pts"
            elif name == 'freehit':
                score = stats['bgw_count'] * 4 + stats['avg_fdr'] * 2
                reason = f"{stats['bgw_count']} BGW players, avg FDR {stats['avg_fdr']}"
            elif name == 'wildcard':
                future_stats = [s for s in gw_stats if s['gw'] > gw]
                future_avg = sum(s['avg_fdr'] for s in future_stats) / len(future_stats) if future_stats else stats['avg_fdr']
                score = stats['avg_fdr'] - future_avg
                reason = f"FDR drops from {stats['avg_fdr']} to {round(future_avg, 1)} after"
            else:
                score = 0
                reason = ''

            if score > best_score:
                best_score = score
                best_gw = gw
                best_reason = reason

        # Confidence based on score spread
        if name == '3xc':
            chip_rec['confidence'] = 'high' if best_score >= 8 else 'medium' if best_score >= 5 else 'low'
        elif name == 'bboost':
            chip_rec['confidence'] = 'high' if best_score >= 8 else 'medium' if best_score >= 4 else 'low'
        elif name == 'freehit':
            chip_rec['confidence'] = 'high' if best_score >= 12 else 'medium' if best_score >= 6 else 'low'
        else:
            chip_rec['confidence'] = 'high' if best_score >= 1.0 else 'medium' if best_score >= 0.3 else 'low'

        chip_rec['best_gw'] = best_gw
        chip_rec['reason'] = best_reason
        recommendations.append(chip_rec)

    return recommendations


# ---------------------------------------------------------------------------
# Chip Squad Optimizer
# ---------------------------------------------------------------------------

VALID_FORMATIONS = [
    (3, 4, 3), (3, 5, 2),
    (4, 3, 3), (4, 4, 2), (4, 5, 1),
    (5, 2, 3), (5, 3, 2), (5, 4, 1),
]


def _detect_gw_scenario(fdr_matrix, target_gw):
    """Return 'bgw', 'dgw', or 'standard' for the target gameweek."""
    teams = fdr_matrix.get('teams', [])
    blank = sum(
        1 for t in teams
        if not any(f.get('gameweek') == target_gw for f in t.get('fixtures', []))
    )
    double = sum(
        1 for t in teams
        if sum(1 for f in t.get('fixtures', []) if f.get('gameweek') == target_gw) >= 2
    )
    if blank >= 4:
        return 'bgw'
    if double >= 6:
        return 'dgw'
    return 'standard'


def _build_player_pool(bootstrap, teams_map):
    """Return eligible players from bootstrap (excludes injured/suspended/unavailable)."""
    bad_status = {'i', 's', 'u'}
    pool = []
    for el in bootstrap.get('elements', []):
        if el.get('status', 'a') in bad_status:
            continue
        chance = el.get('chance_of_playing_next_round')
        if chance is not None and chance < 25:
            continue
        team_info = teams_map.get(el.get('team'), {})
        pool.append({
            'id': el['id'],
            'name': el.get('web_name', '?'),
            'team': team_info.get('short_name', '???'),
            'element_type': el.get('element_type'),
            'now_cost': el.get('now_cost', 0) / 10,
            'ep_next': float(el.get('ep_next') or 0),
            'form': float(el.get('form') or 0),
            'chance_playing': el.get('chance_of_playing_next_round'),
            'news': el.get('news', ''),
            'price': el.get('now_cost', 0) / 10,
            'points': 0,
            'is_vice_captain': False,
        })
    return pool


def _score_player_freehit(player, fdr_matrix, target_gw, scenario):
    """Score a player for Free Hit: ep_next × fdr_mult, adjusted for BGW/DGW."""
    team_fixtures = next(
        (t.get('fixtures', []) for t in fdr_matrix.get('teams', [])
         if t['short_name'] == player['team']),
        []
    )
    gw_fixtures = [f for f in team_fixtures if f.get('gameweek') == target_gw]

    if not gw_fixtures:
        return 0.0

    ep = player['ep_next']
    score = sum(ep * get_fdr_multiplier(f.get('difficulty', 3)) for f in gw_fixtures)

    if len(gw_fixtures) >= 2 and scenario == 'dgw':
        score *= 1.8 / len(gw_fixtures)

    chance = player.get('chance_playing')
    if chance is not None and chance < 100:
        score *= chance / 100.0

    return round(score, 3)


def _score_player_wildcard(player, fdr_matrix, next_5_gws):
    """Score a player for Wildcard: sum of form × fdr_mult across 5 GWs."""
    form = player['form']
    if not form:
        return 0.0
    team_fixtures = next(
        (t.get('fixtures', []) for t in fdr_matrix.get('teams', [])
         if t['short_name'] == player['team']),
        []
    )
    total = 0.0
    for gw in next_5_gws:
        for f in (f for f in team_fixtures if f.get('gameweek') == gw):
            total += form * get_fdr_multiplier(f.get('difficulty', 3))
    chance = player.get('chance_playing')
    if chance is not None and chance < 100:
        total *= chance / 100.0
    return round(total, 3)


def _greedy_squad(player_pool, budget, n_def, n_mid, n_fwd, score_fn, bench_mode):
    """
    Greedily pick 15 players (2 GK, 5 DEF, 5 MID, 3 FWD) for the given formation.
    Returns {'starters': [...], 'bench': [...], 'total_cost': float} or None.
    """
    n_def_bench = 5 - n_def
    n_mid_bench = 5 - n_mid
    n_fwd_bench = 3 - n_fwd

    remaining = budget
    club_count = {}
    used_ids = set()

    def pick(candidates, n, cheap=False):
        nonlocal remaining
        if n == 0:
            return []
        available = [p for p in candidates if p['id'] not in used_ids]
        if cheap:
            sorted_c = sorted(available, key=lambda p: p['now_cost'])
        else:
            sorted_c = sorted(available, key=lambda p: score_fn(p), reverse=True)
        picked = []
        for p in sorted_c:
            if len(picked) >= n:
                break
            if club_count.get(p['team'], 0) >= 3:
                continue
            if p['now_cost'] > remaining:
                continue
            picked.append(p)
            used_ids.add(p['id'])
            club_count[p['team']] = club_count.get(p['team'], 0) + 1
            remaining -= p['now_cost']
        return picked

    by_pos = {
        1: [p for p in player_pool if p['element_type'] == 1],
        2: [p for p in player_pool if p['element_type'] == 2],
        3: [p for p in player_pool if p['element_type'] == 3],
        4: [p for p in player_pool if p['element_type'] == 4],
    }

    # Starters (always best by score/£)
    gk_start = pick(by_pos[1], 1)
    def_start = pick(by_pos[2], n_def)
    mid_start = pick(by_pos[3], n_mid)
    fwd_start = pick(by_pos[4], n_fwd)

    if (len(gk_start) < 1 or len(def_start) < n_def
            or len(mid_start) < n_mid or len(fwd_start) < n_fwd):
        return None

    # Bench (cheap for FH, scored for WC)
    cheap = (bench_mode == 'freehit')
    gk_bench = pick(by_pos[1], 1, cheap=cheap)
    def_bench = pick(by_pos[2], n_def_bench, cheap=cheap)
    mid_bench = pick(by_pos[3], n_mid_bench, cheap=cheap)
    fwd_bench = pick(by_pos[4], n_fwd_bench, cheap=cheap)

    bench = gk_bench + def_bench + mid_bench + fwd_bench
    if len(bench) != 4:
        return None

    return {
        'starters': gk_start + def_start + mid_start + fwd_start,
        'bench': bench,
        'total_cost': round(budget - remaining, 1),
    }


def _optimise_chip_squad(player_pool, budget, score_fn, bench_mode,
                          current_squad_ids=None, chip_name='freehit',
                          target_gw=None, next_5_gws=None):
    """
    Try all valid formations, return the squad with highest starting-XI xP.
    Returns the recommended_squad dict or None if no valid squad found.
    """
    best_result = None
    best_score = -1.0
    best_formation = None

    for n_def, n_mid, n_fwd in VALID_FORMATIONS:
        result = _greedy_squad(player_pool, budget, n_def, n_mid, n_fwd, score_fn, bench_mode)
        if not result:
            continue
        total_xp = sum(score_fn(p) for p in result['starters'])
        if total_xp > best_score:
            best_score = total_xp
            best_result = result
            best_formation = f"{n_def}-{n_mid}-{n_fwd}"

    if not best_result:
        return None

    starters = best_result['starters']
    bench = best_result['bench']

    # Annotate xp and captain
    for p in starters + bench:
        p['xp'] = round(score_fn(p), 1)
        p['is_captain'] = False
        p.setdefault('is_vice_captain', False)
        p.setdefault('news', '')

    captain = max(starters, key=lambda p: p['ep_next'], default=None)
    if captain:
        captain['is_captain'] = True

    # Wildcard diff
    diff = None
    if chip_name == 'wildcard' and current_squad_ids:
        opt_ids = {p['id'] for p in starters + bench}
        keep_ids = current_squad_ids & opt_ids
        bring_in_ids = opt_ids - current_squad_ids
        all_15 = starters + bench
        diff = {
            'keep': [p for p in all_15 if p['id'] in keep_ids],
            'bring_in': [p for p in all_15 if p['id'] in bring_in_ids],
        }

    # Horizon label
    if chip_name == 'freehit' and target_gw:
        horizon_label = f"GW {target_gw}"
    elif next_5_gws:
        horizon_label = f"next 5 GWs (GW {next_5_gws[0]}–{next_5_gws[-1]})"
    else:
        horizon_label = "next 5 GWs"

    return {
        'starters': starters,
        'bench': bench,
        'formation': best_formation,
        'total_cost': best_result['total_cost'],
        'budget': budget,
        'horizon_label': horizon_label,
        'diff': diff,
    }


@my_team_bp.route('/login', methods=['GET'])
def login_page():
    """Marketing-style login page for connecting FPL team"""
    # If already connected, redirect to my-team
    if 'fpl_team_id' in session:
        return redirect(url_for('my_team.my_team'))

    # Check for remembered Team ID cookie
    remembered_team_id = request.cookies.get('remembered_team_id')
    return render_template('login.html', remembered_team_id=remembered_team_id)


@my_team_bp.route('/my-team')
def my_team():
    """My Team page - requires team ID or FPL login"""
    # Check if team ID is set or logged in
    if 'fpl_team_id' not in session and 'fpl_logged_in' not in session:
        return redirect(url_for('my_team.connect'))

    # Determine which client to use
    auth_client = get_authenticated_client()
    client = get_fpl_client()
    is_authenticated = auth_client is not None

    # Get bootstrap data for player info
    bootstrap = client.get_bootstrap_static()
    if not bootstrap:
        flash('Could not fetch FPL data. Please try again.', 'error')
        return redirect(url_for('my_team.connect'))

    # Build player lookup
    players_map = {p['id']: p for p in bootstrap.get('elements', [])}
    teams_map = {t['id']: t for t in bootstrap.get('teams', [])}
    positions_map = {p['id']: p for p in bootstrap.get('element_types', [])}

    # Get current gameweek info
    service = get_fpl_service()
    current_gw = service.get_current_gameweek()

    # Check if current GW is finished (need next GW data)
    current_gw_finished = False
    for event in bootstrap.get('events', []):
        if event['id'] == current_gw:
            current_gw_finished = event.get('finished', False)
            break

    # Determine team_id
    if is_authenticated:
        # Get team ID from authenticated session
        user_info = auth_client.get_user_info()
        if user_info and 'player' in user_info:
            team_id = user_info['player'].get('entry')
            session['fpl_team_id'] = team_id  # Store for other features
        else:
            flash('Could not fetch your team info. Please login again.', 'error')
            from services.jwt_store import delete as _jwt_delete
            _jwt_delete(session.pop('fpl_jwt_ref', None))
            session.pop('fpl_logged_in', None)
            return redirect(url_for('my_team.connect'))
    else:
        team_id = session.get('fpl_team_id')

    if not team_id:
        flash('No team connected.', 'error')
        return redirect(url_for('my_team.connect'))

    # Check if force refresh was requested
    force_refresh = session.pop('force_refresh', False)

    # Fetch team picks
    my_team_data = None
    using_pending_picks = False
    if is_authenticated:
        pending_data = auth_client.get_my_team(team_id)
        if pending_data and 'picks' in pending_data:
            my_team_data = pending_data
            using_pending_picks = True
    if not my_team_data:
        my_team_data = client.get_team_picks(team_id, current_gw, force_refresh=force_refresh)
        if current_gw_finished and my_team_data:
            next_gw_data = client.get_team_picks(team_id, current_gw + 1, force_refresh=force_refresh)
            if next_gw_data and next_gw_data.get('picks'):
                my_team_data = next_gw_data
                using_pending_picks = True

    # Fetch team info
    team_info = client.get_team_info(team_id)

    # Sync Manager DNA
    manager_dna_status = None
    _user_id = session.get('user_id')
    dna_service = None
    if _user_id:
        try:
            from services.manager_dna import get_dna_service
            dna_service = get_dna_service()
            sync_status = dna_service.get_sync_status(_user_id)
            if not sync_status.get('sync_complete'):
                dna_service.sync_manager_decisions(_user_id, team_id)
                sync_status = dna_service.get_sync_status(_user_id)
            manager_dna_status = sync_status
        except Exception as e:
            logger.error(f"Error syncing Manager DNA: {e}")

    if _user_id and dna_service:
        # Patience scoring
        try:
            patience_data = dna_service.compute_patience_score(_user_id, get_current_season())
            if manager_dna_status is None:
                manager_dna_status = {}
            manager_dna_status['patience'] = patience_data
        except Exception as e:
            logger.warning(f"Patience scoring error: {e}")

        # Auto-populate decision quality scores (last 5 GWs only, graceful)
        try:
            from services.decision_quality import get_decision_quality_service
            dq_svc = get_decision_quality_service()
            recent = dna_service.get_recent_decisions(_user_id, limit=5)
            for decision in recent:
                t_ins = decision.get('transfers_in') or []
                t_outs = decision.get('transfers_out') or []
                for i, t_in in enumerate(t_ins):
                    if i < len(t_outs):
                        t_out = t_outs[i]
                        if t_in.get('player_id') and t_out.get('player_id'):
                            dq_svc.record_decision(
                                user_id=_user_id, season=get_current_season(),
                                gameweek=decision['gameweek'],
                                player_in_id=t_in['player_id'], player_in_name=t_in.get('name', ''),
                                player_out_id=t_out['player_id'], player_out_name=t_out.get('name', ''),
                                hours_before_deadline=decision.get('transfer_hours_before_deadline')
                            )
        except Exception as e:
            logger.warning(f"DQ sync error: {e}")

    if not my_team_data or not team_info:
        # During the season rollover gap, FPL has no picks for the upcoming
        # season until team selection opens. Don't treat that as a bad Team ID
        # (which would wrongly disconnect the user) — show a friendly state.
        if is_offseason(bootstrap):
            flash("The new FPL season hasn't kicked off yet — your squad and "
                  "analysis return once FPL opens team selection.", 'info')
            return render_template('connect_team.html', active_page='my_team')
        flash('Could not fetch team data. Please check your Team ID.', 'error')
        session.pop('fpl_team_id', None)
        return redirect(url_for('my_team.connect'))

    # Track when data was last fetched
    session['team_last_updated'] = datetime.now().isoformat()

    # Calculate data freshness for display
    data_age = "Just now"
    last_updated_display = datetime.now().strftime('%I:%M %p')
    if 'team_last_updated' in session:
        try:
            last_dt = datetime.fromisoformat(session['team_last_updated'])
            last_updated_display = last_dt.strftime('%I:%M %p')
            age_seconds = (datetime.now() - last_dt).total_seconds()
            if age_seconds < 60:
                data_age = "Just now"
            elif age_seconds < 3600:
                data_age = f"{int(age_seconds / 60)} min ago"
            elif age_seconds < 86400:
                data_age = f"{int(age_seconds / 3600)}h ago"
            else:
                data_age = f"{int(age_seconds / 86400)}d ago"
        except:
            pass

    # Process picks into starting XI and subs
    picks = my_team_data.get('picks', [])
    starting_xi = []
    subs = []

    # Press-conference signals keyed by element id (best-effort: a press-conf
    # failure must never break My Team). Leads with FPL's official status/chance,
    # enriched with the manager-quote signal when one exists.
    signal_by_id = {}
    try:
        from scripts.utils.infer_season import infer_season
        from services.player_availability import signals_by_element_id
        from services.press_conferences import get_press_conference_service
        _signals = get_press_conference_service().get_signals(
            current_gw, infer_season(), min_confidence=0.0)
        signal_by_id = signals_by_element_id(_signals, bootstrap.get('elements', []))
    except Exception:
        logger.warning("Press-conference signals unavailable for My Team", exc_info=True)

    from services.player_availability import summarize_availability

    for pick in picks:
        player_id = pick['element']
        player_info = players_map.get(player_id, {})
        team_info_player = teams_map.get(player_info.get('team'), {})
        position_info = positions_map.get(player_info.get('element_type'), {})

        sig = signal_by_id.get(player_id)
        player_data = {
            'id': player_id,
            'name': player_info.get('web_name', 'Unknown'),
            'full_name': f"{player_info.get('first_name', '')} {player_info.get('second_name', '')}",
            'team': team_info_player.get('short_name', '???'),
            'team_name': team_info_player.get('name', 'Unknown'),
            'position': position_info.get('singular_name_short', '?'),
            'price': player_info.get('now_cost', 0) / 10,
            'points': player_info.get('total_points', 0),
            'form': player_info.get('form', '0.0'),
            'is_captain': pick.get('is_captain', False),
            'is_vice_captain': pick.get('is_vice_captain', False),
            'multiplier': pick.get('multiplier', 1),
            'news': player_info.get('news', ''),
            'chance_playing': player_info.get('chance_of_playing_next_round'),
            'status': player_info.get('status', 'a'),
            'availability': summarize_availability(
                player_info.get('status', 'a'),
                player_info.get('chance_of_playing_next_round'),
                sig),
            'pc_signal': (sig or {}).get('signal'),
            'pc_quote': (sig or {}).get('quote') or '',
            'pc_confidence': (sig or {}).get('confidence'),
        }

        if pick['position'] <= 11:
            starting_xi.append(player_data)
        else:
            subs.append(player_data)

    # Organize by position for pitch display
    gk = [p for p in starting_xi if p['position'] == 'GKP']
    defs = [p for p in starting_xi if p['position'] == 'DEF']
    mids = [p for p in starting_xi if p['position'] == 'MID']
    fwds = [p for p in starting_xi if p['position'] == 'FWD']

    # EO tier classification for squad
    eo_data = {}
    try:
        from services.herd_pressure import get_herd_service
        herd = get_herd_service()
        all_ids = [p.get('id') for p in (gk + defs + mids + fwds + subs) if p.get('id')]
        eo_data = herd.classify_squad_eo_exposure(all_ids, current_gw, get_current_season())
    except Exception as e:
        logger.warning(f"EO classification error: {e}")

    # Fetch additional data sequentially
    team_history = client.get_team_history(team_id)
    ft_info = client.get_free_transfers(team_id)
    fdr_matrix = service.get_fixture_difficulty_matrix(5)

    # Get team summary
    entry_history = my_team_data.get('entry_history', {})

    # Fallback: if entry_history is empty (e.g. authenticated my-team endpoint or next GW),
    # use the latest entry from team history
    if not entry_history.get('value'):
        if team_history and team_history.get('current'):
            entry_history = team_history['current'][-1]

    summary = {
        'total_points': team_info.get('summary_overall_points', 0),
        'overall_rank': team_info.get('summary_overall_rank', 0),
        'team_value': entry_history.get('value', 0) / 10,
        'bank': entry_history.get('bank', 0) / 10,
        'gw_points': None if using_pending_picks else entry_history.get('points', 0),
        'gw_rank': None if using_pending_picks else entry_history.get('rank', 0),
        'team_name': team_info.get('name', 'My Team'),
        'manager_name': f"{team_info.get('player_first_name', '')} {team_info.get('player_last_name', '')}",
        'transfers_made': team_info.get('last_deadline_total_transfers', 0),
        'free_transfers': ft_info.get('free_transfers', 1),
        'remaining_transfers': ft_info.get('remaining_transfers', 1),
        'transfers_this_gw': ft_info.get('transfers_made_this_gw', 0),
        'ft_status': ft_info.get('status', ''),
        'points_hit': ft_info.get('points_hit', 0),
        'chip_active': ft_info.get('chip_active', False),
    }

    # Process team history for chips and GW points
    chips_data = []
    gw_history = []
    if team_history:
        chips_data = team_history.get('chips', [])
        gw_avg_map = {e['id']: e.get('average_entry_score', 0) for e in bootstrap.get('events', [])}
        for entry in team_history.get('current', []):
            entry['average'] = gw_avg_map.get(entry.get('event'), 0)
        gw_history = list(reversed(team_history.get('current', [])))

    # Determine which half of season we're in (GW 1-19 = first half, GW 20-38 = second half)
    is_second_half = current_gw >= 20

    # All available chips (refresh at mid-season - 1 per half, not cumulative)
    all_chips = [
        {'name': 'wildcard', 'label': 'Wildcard', 'icon': 'sync_alt', 'description': 'Unlimited free transfers'},
        {'name': 'freehit', 'label': 'Free Hit', 'icon': 'swap_horiz', 'description': 'Temporary team for 1 GW'},
        {'name': 'bboost', 'label': 'Bench Boost', 'icon': 'groups', 'description': 'Bench players score'},
        {'name': '3xc', 'label': 'Triple Captain', 'icon': 'military_tech', 'description': '3x captain points'},
    ]

    # Check chip availability based on current half of season
    chips = []
    for chip in all_chips:
        chip_copy = chip.copy()

        # Count uses in each half
        first_half_use = any(c['name'] == chip['name'] and c.get('event', 0) < 20 for c in chips_data)
        second_half_use = any(c['name'] == chip['name'] and c.get('event', 0) >= 20 for c in chips_data)

        # Chip is available if not used in current half
        if is_second_half:
            chip_copy['available'] = not second_half_use
            chip_copy['used_this_half'] = second_half_use
        else:
            chip_copy['available'] = not first_half_use
            chip_copy['used_this_half'] = first_half_use

        # Show total season usage
        total_uses = (1 if first_half_use else 0) + (1 if second_half_use else 0)
        chip_copy['total_uses'] = total_uses
        chip_copy['status'] = 'Used' if chip_copy['used_this_half'] else 'Available'

        chips.append(chip_copy)

    # Get leagues from team_info
    leagues_data = team_info.get('leagues', {})
    leagues = []

    # Classic leagues (including private leagues)
    for league in leagues_data.get('classic', []):
        # Skip very large public leagues (like Overall, country leagues)
        if league.get('league_type') == 's' and league.get('rank_count', 0) > 100000:
            continue
        leagues.append({
            'id': league.get('id'),
            'name': league.get('name'),
            'rank': league.get('entry_rank'),
            'last_rank': league.get('entry_last_rank'),
            'type': 'classic',
        })

    # H2H leagues
    for league in leagues_data.get('h2h', []):
        leagues.append({
            'id': league.get('id'),
            'name': league.get('name'),
            'rank': league.get('entry_rank'),
            'last_rank': league.get('entry_last_rank'),
            'type': 'h2h',
        })

    # Sort by rank
    leagues.sort(key=lambda x: x.get('rank') or 999999)

    # Filter FDR to only show squad teams and detect DGW teams
    squad_teams = list(set(p['team'] for p in starting_xi + subs))
    squad_fdr = []
    dgw_teams = set()
    for team_data in fdr_matrix.get('teams', []):
        if team_data['short_name'] in squad_teams:
            squad_fdr.append(team_data)
        first_fix = team_data.get('fixtures', [None])[0]
        if first_fix and first_fix.get('is_dgw'):
            dgw_teams.add(team_data['short_name'])

    # Build team fixtures map for watchlist
    team_fixtures_map = {t['short_name']: t.get('fixtures', [])[:3] for t in fdr_matrix.get('teams', [])}

    # Calculate predicted points for ALL 15 squad members
    all_squad = starting_xi + subs
    current_starting_ids = {p['id'] for p in starting_xi}
    for player in all_squad:
        player['predicted_pts'] = _predict_player_pts(player, team_fixtures_map)
        player['is_current_starter'] = player['id'] in current_starting_ids

    # Predicted team points for current lineup (using dynamic FDR multipliers)
    predicted_team_points = 0.0
    for player in starting_xi:
        pred = player['predicted_pts'] * player.get('multiplier', 1)
        predicted_team_points += pred
    predicted_team_points = round(predicted_team_points, 1)

    # Get watchlist players
    watchlist_ids = session.get('watchlist', [])
    watchlist = []
    for pid in watchlist_ids[:10]:  # Limit to 10
        player_info = players_map.get(pid)
        if player_info:
            team_info_player = teams_map.get(player_info.get('team'), {})
            position_info = positions_map.get(player_info.get('element_type'), {})
            team_short = team_info_player.get('short_name', '???')
            transfers_in = player_info.get('transfers_in_event', 0)
            transfers_out = player_info.get('transfers_out_event', 0)
            net_transfers = transfers_in - transfers_out
            watchlist.append({
                'id': pid,
                'name': player_info.get('web_name', 'Unknown'),
                'team': team_short,
                'position': position_info.get('singular_name_short', '?'),
                'price': player_info.get('now_cost', 0) / 10,
                'form': player_info.get('form', '0.0'),
                'points': player_info.get('total_points', 0),
                'news': player_info.get('news', ''),
                'status': player_info.get('status', 'a'),
                'fixtures': team_fixtures_map.get(team_short, []),
                'transfers_in': transfers_in,
                'transfers_out': transfers_out,
                'net_transfers': net_transfers,
                'is_rising': net_transfers > 50000,
                'is_falling': net_transfers < -50000,
            })

    # Determine display gameweek
    display_gw = current_gw
    if using_pending_picks:
        # Find next gameweek number
        for event in bootstrap.get('events', []):
            if event.get('is_next'):
                display_gw = event['id']
                break

    return render_template(
        'my_team.html',
        gameweek=display_gw,
        gk=gk,
        defs=defs,
        mids=mids,
        fwds=fwds,
        subs=subs,
        summary=summary,
        chips=chips,
        leagues=leagues[:10],  # Top 10 leagues
        watchlist=watchlist,
        squad_fdr=squad_fdr[:5],
        fdr_gameweeks=fdr_matrix.get('gameweeks', [])[:5],
        dgw_teams=dgw_teams,
        active_page='my_team',
        is_authenticated=is_authenticated,
        using_pending_picks=using_pending_picks,
        manager_dna_status=manager_dna_status,
        team_fixtures_map=team_fixtures_map,
        predicted_team_points=predicted_team_points,
        gw_history=gw_history,
        data_age=data_age,
        last_updated=last_updated_display,
        eo_data=eo_data
    )


@my_team_bp.route('/my-team/decisions')
def decisions():
    """Decision Quality page — shows 2x2 matrix and scored transfers."""
    user_id = session.get('user_id')
    if not user_id:
        return redirect(url_for('my_team.connect'))

    try:
        from services.decision_quality import get_decision_quality_service
        dq_svc = get_decision_quality_service()
        season = get_current_season()
        decision_matrix = dq_svc.get_decision_matrix(user_id, season)
        dqa = dq_svc.compute_decision_quality_average(user_id, season)
        decisions_list = dq_svc.get_decisions_for_user(user_id, season, limit=30)
    except Exception as e:
        logger.error(f"Decisions page error: {e}")
        decision_matrix = {'good_good': [], 'good_bad': [], 'bad_good': [], 'bad_bad': [], 'pending': []}
        dqa = {'avg_score': 0, 'total_decisions': 0, 'outcome_rate': None}
        decisions_list = []

    return render_template(
        'decisions.html',
        decision_matrix=decision_matrix,
        dqa=dqa,
        decisions=decisions_list,
        active_page='my_team'
    )


@my_team_bp.route('/team-analysis')
@premium_required()
def team_analysis():
    """Team Analysis page - suggested lineup, chip planner, score, fixtures"""
    if 'fpl_team_id' not in session and 'fpl_logged_in' not in session:
        return redirect(url_for('my_team.connect'))

    auth_client = get_authenticated_client()
    client = get_fpl_client()
    is_authenticated = auth_client is not None

    # Determine team_id
    if is_authenticated:
        user_info = auth_client.get_user_info()
        if user_info and 'player' in user_info:
            team_id = user_info['player'].get('entry')
        else:
            flash('Could not fetch your team info.', 'error')
            return redirect(url_for('my_team.my_team'))
    else:
        team_id = session.get('fpl_team_id')

    if not team_id:
        return redirect(url_for('my_team.connect'))

    # Parallel fetch all data needed for analysis
    executor = ThreadPoolExecutor(max_workers=4)

    service = get_fpl_service()
    current_gw = service.get_current_gameweek()

    # Check if current GW is finished
    bootstrap = client.get_bootstrap_static()
    if not bootstrap:
        flash('Could not fetch FPL data.', 'error')
        return redirect(url_for('my_team.my_team'))

    current_gw_finished = False
    for event in bootstrap.get('events', []):
        if event['id'] == current_gw:
            current_gw_finished = event.get('finished', False)
            break

    def _fetch_team_picks():
        data = None
        pending = False
        if is_authenticated:
            pending_data = auth_client.get_my_team(team_id)
            if pending_data and 'picks' in pending_data:
                data = pending_data
                pending = True
        if not data:
            data = client.get_team_picks(team_id, current_gw)
            if current_gw_finished and data:
                next_gw_data = client.get_team_picks(team_id, current_gw + 1)
                if next_gw_data and next_gw_data.get('picks'):
                    data = next_gw_data
                    pending = True
        return data, pending

    def _fetch_team_score():
        try:
            from services.team_scoring import get_team_scoring_service
            scoring_service = get_team_scoring_service()
            return scoring_service.compute_fanap_team_score(
                team_id=team_id,
                horizon_gws=5
            )
        except Exception as e:
            logger.warning(f"Could not calculate team score: {e}")
            return None

    fut_picks = executor.submit(_fetch_team_picks)
    fut_team_info = executor.submit(client.get_team_info, team_id)
    fut_history = executor.submit(client.get_team_history, team_id)
    fut_fdr = executor.submit(service.get_fixture_difficulty_matrix, 5)
    fut_score = executor.submit(_fetch_team_score)

    my_team_data, using_pending_picks = fut_picks.result()
    team_info_data = fut_team_info.result()
    team_history = fut_history.result()
    fdr_matrix = fut_fdr.result()
    team_score = fut_score.result()

    executor.shutdown(wait=False)

    if not my_team_data or not team_info_data:
        # In the rollover gap, defer to my_team's friendly offseason state
        # rather than showing a generic error.
        if not is_offseason(bootstrap):
            flash('Could not fetch team data.', 'error')
        return redirect(url_for('my_team.my_team'))

    # Build lookups
    players_map = {p['id']: p for p in bootstrap.get('elements', [])}
    teams_map = {t['id']: t for t in bootstrap.get('teams', [])}
    positions_map = {p['id']: p for p in bootstrap.get('element_types', [])}

    # Process picks
    picks = my_team_data.get('picks', [])
    starting_xi = []
    subs = []
    for pick in picks:
        player_id = pick['element']
        player_info = players_map.get(player_id, {})
        team_info_player = teams_map.get(player_info.get('team'), {})
        position_info = positions_map.get(player_info.get('element_type'), {})
        player_data = {
            'id': player_id,
            'name': player_info.get('web_name', 'Unknown'),
            'full_name': f"{player_info.get('first_name', '')} {player_info.get('second_name', '')}",
            'team': team_info_player.get('short_name', '???'),
            'team_name': team_info_player.get('name', 'Unknown'),
            'position': position_info.get('singular_name_short', '?'),
            'price': player_info.get('now_cost', 0) / 10,
            'points': player_info.get('total_points', 0),
            'form': player_info.get('form', '0.0'),
            'is_captain': pick.get('is_captain', False),
            'is_vice_captain': pick.get('is_vice_captain', False),
            'multiplier': pick.get('multiplier', 1),
            'news': player_info.get('news', ''),
            'chance_playing': player_info.get('chance_of_playing_next_round'),
        }
        if pick['position'] <= 11:
            starting_xi.append(player_data)
        else:
            subs.append(player_data)

    # Build team fixtures map
    team_fixtures_map = {t['short_name']: t.get('fixtures', [])[:3] for t in fdr_matrix.get('teams', [])}

    # Predicted points for all squad members
    all_squad = starting_xi + subs
    current_starting_ids = {p['id'] for p in starting_xi}
    for player in all_squad:
        player['predicted_pts'] = _predict_player_pts(player, team_fixtures_map)
        player['is_current_starter'] = player['id'] in current_starting_ids

    # Optimal lineup
    optimal_lineup = _compute_optimal_lineup(all_squad, current_starting_ids)

    # Chips availability
    chips_data = team_history.get('chips', []) if team_history else []
    is_second_half = current_gw >= 20
    all_chips = [
        {'name': 'wildcard', 'label': 'Wildcard', 'icon': 'sync_alt', 'description': 'Unlimited free transfers'},
        {'name': 'freehit', 'label': 'Free Hit', 'icon': 'swap_horiz', 'description': 'Temporary team for 1 GW'},
        {'name': 'bboost', 'label': 'Bench Boost', 'icon': 'groups', 'description': 'Bench players score'},
        {'name': '3xc', 'label': 'Triple Captain', 'icon': 'military_tech', 'description': '3x captain points'},
    ]
    chips = []
    for chip in all_chips:
        chip_copy = chip.copy()
        first_half_use = any(c['name'] == chip['name'] and c.get('event', 0) < 20 for c in chips_data)
        second_half_use = any(c['name'] == chip['name'] and c.get('event', 0) >= 20 for c in chips_data)
        if is_second_half:
            chip_copy['available'] = not second_half_use
            chip_copy['used_this_half'] = second_half_use
        else:
            chip_copy['available'] = not first_half_use
            chip_copy['used_this_half'] = first_half_use
        total_uses = (1 if first_half_use else 0) + (1 if second_half_use else 0)
        chip_copy['total_uses'] = total_uses
        chip_copy['status'] = 'Used' if chip_copy['used_this_half'] else 'Available'
        chips.append(chip_copy)

    # Chip recommendations (timing)
    chip_recommendations = _compute_chip_recommendations(chips, all_squad, fdr_matrix, team_fixtures_map)

    # Chip squad optimizer — attach recommended_squad to FH and WC chips
    try:
        import time as _time
        _t0 = _time.perf_counter()

        # Budget: team value + bank. Prefer team_history (most reliable on analysis page).
        budget = 0.0
        if team_history and team_history.get('current'):
            latest = team_history['current'][-1]
            budget = (latest.get('value', 0) + latest.get('bank', 0)) / 10
        if not budget:
            entry_history = my_team_data.get('entry_history', {})
            budget = (entry_history.get('value', 0) + entry_history.get('bank', 0)) / 10

        if not budget:
            raise ValueError("Could not determine squad budget (value+bank=0)")

        player_pool = _build_player_pool(bootstrap, teams_map)
        if not player_pool:
            raise ValueError("Player pool is empty")

        current_squad_ids = {p['id'] for p in all_squad}
        next_5_gws = fdr_matrix.get('gameweeks', [])[:5]

        # Resolve target GW (next GW when current is finished)
        target_gw = current_gw
        if using_pending_picks:
            for event in bootstrap.get('events', []):
                if event.get('is_next'):
                    target_gw = event['id']
                    break

        for chip in chip_recommendations:
            if not chip.get('available'):
                continue

            if chip['name'] == 'freehit':
                scenario = _detect_gw_scenario(fdr_matrix, target_gw)
                def _fh_score(p, _s=scenario, _gw=target_gw, _fdr=fdr_matrix):
                    return _score_player_freehit(p, _fdr, _gw, _s)
                result = _optimise_chip_squad(
                    player_pool, budget, _fh_score, 'freehit',
                    chip_name='freehit', target_gw=target_gw, next_5_gws=next_5_gws,
                )
                if result:
                    result['scenario'] = scenario
                    chip['recommended_squad'] = result

            elif chip['name'] == 'wildcard':
                def _wc_score(p, _gws=next_5_gws, _fdr=fdr_matrix):
                    return _score_player_wildcard(p, _fdr, _gws)
                result = _optimise_chip_squad(
                    player_pool, budget, _wc_score, 'wildcard',
                    current_squad_ids=current_squad_ids,
                    chip_name='wildcard', next_5_gws=next_5_gws,
                )
                if result:
                    chip['recommended_squad'] = result

        logger.debug(f"Chip optimizer ran in {(_time.perf_counter() - _t0)*1000:.0f}ms")
    except Exception as e:
        logger.warning(f"Chip optimizer error: {e}")

    # Squad FDR
    squad_teams = list(set(p['team'] for p in all_squad))
    squad_fdr = []
    for team_data in fdr_matrix.get('teams', []):
        if team_data['short_name'] in squad_teams:
            squad_fdr.append(team_data)

    # Display GW
    display_gw = current_gw
    if using_pending_picks:
        for event in bootstrap.get('events', []):
            if event.get('is_next'):
                display_gw = event['id']
                break

    team_name = team_info_data.get('name', 'My Team')

    team_fixtures_map = {t['short_name']: t.get('fixtures', [])[:3] for t in fdr_matrix.get('teams', [])}

    return render_template(
        'team_analysis.html',
        gameweek=display_gw,
        team_name=team_name,
        optimal_lineup=optimal_lineup,
        chip_recommendations=chip_recommendations,
        team_score=team_score,
        squad_fdr=squad_fdr[:5],
        fdr_gameweeks=fdr_matrix.get('gameweeks', [])[:5],
        active_page='my_team',
        using_pending_picks=using_pending_picks,
        team_fixtures_map=team_fixtures_map,
    )


@my_team_bp.route('/connect', methods=['GET', 'POST'])
def connect():
    """Connect FPL Team by ID"""
    if request.method == 'POST':
        team_id = request.form.get('team_id', '').strip()
        email = request.form.get('email', '').strip()
        # Wave / Marketing Phase 1 — captured once at user creation, never overwritten
        referral_source = (request.form.get('referral_source') or '').strip() or None
        referral_source_other = (request.form.get('referral_source_other') or '').strip() or None

        if not team_id:
            flash('Please enter your Team ID.', 'error')
            return render_template('connect_team.html', active_page='my_team')

        # Validate team ID is numeric
        try:
            team_id = int(team_id)
        except ValueError:
            flash('Team ID must be a number.', 'error')
            return render_template('connect_team.html', active_page='my_team')

        # Verify team exists
        client = get_fpl_client()
        team_info = client.get_team_info(team_id)

        if team_info:
            session['fpl_team_id'] = team_id
            session.pop('demo_mode', None)  # real connection exits demo mode
            manager = f"{team_info.get('player_first_name', '')} {team_info.get('player_last_name', '')}"

            # If email provided, create/update user for Manager DNA tracking
            if email:
                try:
                    from services.manager_dna import get_dna_service
                    dna_service = get_dna_service()
                    user_id = dna_service.create_or_get_user(
                        email,
                        team_id,
                        referral_source=referral_source,
                        referral_source_other=referral_source_other,
                    )
                    session['user_id'] = user_id
                    session['user_email'] = email
                    logger.info(f"User {user_id} connected with email {email} and team {team_id}")
                    try:
                        from services.subscription_service import get_subscription_service
                        get_subscription_service().start_trial(user_id)
                    except Exception as trial_err:
                        logger.error(f"Error starting trial for user {user_id}: {trial_err}")
                    flash(f"Connected to {team_info.get('name', 'team')} ({manager.strip()})! Manager DNA tracking enabled.", 'success')
                except Exception as e:
                    logger.error(f"Error creating user for DNA tracking: {e}")
                    flash(f"Connected to {team_info.get('name', 'team')} ({manager.strip()})!", 'success')
            else:
                # No email — try to restore user_id from previous sessions via team_id
                try:
                    from services.manager_dna import get_dna_service
                    dna_service = get_dna_service()
                    existing_user = dna_service.get_user_by_team_id(team_id)
                    if existing_user:
                        session['user_id'] = existing_user['id']
                        session['user_email'] = existing_user.get('email', '')
                        logger.info(f"Restored user {existing_user['id']} via team_id {team_id}")
                except Exception as e:
                    logger.error(f"Error restoring user by team_id: {e}")
                flash(f"Connected to {team_info.get('name', 'team')} ({manager.strip()})!", 'success')

            # Sync watchlist from DB after connect
            _sync_watchlist_from_db()

            # Handle Remember Me cookie
            response = make_response(redirect(url_for('my_team.my_team')))
            if request.form.get('remember_me'):
                response.set_cookie(
                    'remembered_team_id',
                    str(team_id),
                    max_age=7*24*60*60,  # 7 days (F-17)
                    httponly=True,
                    secure=True,
                    samesite='Lax'
                )
            else:
                # Clear the cookie if unchecked
                response.delete_cookie('remembered_team_id')
            return response

        flash('Team not found. Please check your Team ID.', 'error')
        return render_template('connect_team.html', active_page='my_team')

    return render_template('connect_team.html', active_page='my_team')


# Curated demo team — a genuine top-rank public team so Decision Quality,
# Manager DNA, and Scout surfaces have rich data to show. Overridable via env.
DEMO_TEAM_ID = int(os.getenv('DEMO_TEAM_ID', '314'))


@my_team_bp.route('/demo')
def demo():
    """
    Browse-without-connecting mode (Marketing Phase 2, Fix 1).

    Loads a curated public team into the session and flags it as demo so the
    whole existing dashboard renders without the visitor having to find their
    own Team ID. A banner (base.html) offers to connect their real team.
    """
    session['fpl_team_id'] = DEMO_TEAM_ID
    session['demo_mode'] = True
    # Demo is read-only exploration: no email, no DNA tracking, no trial.
    session.pop('user_id', None)
    session.pop('user_email', None)
    session.pop('fpl_logged_in', None)
    return redirect(url_for('my_team.my_team'))


@my_team_bp.route('/disconnect')
def disconnect():
    """Disconnect team and logout"""
    session.pop('fpl_team_id', None)
    session.pop('demo_mode', None)
    from services.jwt_store import delete as _jwt_delete
    _jwt_delete(session.pop('fpl_jwt_ref', None))
    session.pop('fpl_logged_in', None)
    session.pop('team_last_updated', None)
    session.pop('user_id', None)
    session.pop('user_email', None)
    flash('Team disconnected.', 'info')
    return redirect(url_for('my_team.connect'))


@my_team_bp.route('/refresh-team', methods=['POST'])
def refresh_team():
    """Manually refresh FPL team data by clearing cache"""
    if 'fpl_team_id' not in session:
        flash('No team connected.', 'error')
        return redirect(url_for('my_team.connect'))

    team_id = session.get('fpl_team_id')

    try:
        # Clear all API caches (team picks, bootstrap, team info)
        from scripts.fpl_api_client import clear_cache
        clear_cache()

        # Clear scoring service internal caches so Fanap score recalculates
        from services.team_scoring import clear_scoring_cache
        clear_scoring_cache()

        # Set flag to force refresh on next page load
        session['force_refresh'] = True

        # Update session timestamp
        session['team_last_updated'] = datetime.now().isoformat()
        flash('Team data refreshed!', 'success')

    except Exception as e:
        logger.error(f"Error refreshing team: {e}")
        flash(f'Error refreshing team data.', 'error')

    return redirect(url_for('my_team.my_team'))


def _client_ip() -> str:
    """Client IP resolved by ProxyFix in flask_app.py."""
    return request.remote_addr or 'unknown'


@my_team_bp.route('/watchlist/add/<int:player_id>', methods=['POST'])
def watchlist_add(player_id):
    """Add player to watchlist"""
    watchlist = session.get('watchlist', [])
    if player_id not in watchlist:
        watchlist.append(player_id)
        session['watchlist'] = watchlist
        session.modified = True
        _persist_watchlist()
    # Return JSON for AJAX calls
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return {'status': 'added', 'player_id': player_id}
    return redirect(request.referrer or url_for('my_team.my_team'))


@my_team_bp.route('/watchlist/remove/<int:player_id>', methods=['POST'])
def watchlist_remove(player_id):
    """Remove player from watchlist"""
    watchlist = session.get('watchlist', [])
    if player_id in watchlist:
        watchlist.remove(player_id)
        session['watchlist'] = watchlist
        session.modified = True
        _persist_watchlist()
    # Return JSON for AJAX calls
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return {'status': 'removed', 'player_id': player_id}
    return redirect(request.referrer or url_for('my_team.my_team'))


@my_team_bp.route('/watchlist/add-by-name', methods=['POST'])
def watchlist_add_by_name():
    """Add player to watchlist by name (looks up FPL ID)"""
    player_name = request.form.get('player_name', '').strip()
    if not player_name:
        flash('Player name required', 'error')
        return redirect(request.referrer or url_for('my_team.my_team'))

    # Look up player ID from FPL API
    client = get_fpl_client()
    bootstrap = client.get_bootstrap_static()
    if not bootstrap:
        flash('Could not fetch player data', 'error')
        return redirect(request.referrer or url_for('my_team.my_team'))

    # Find player by name (web_name or full name). Require a unique match —
    # two players can share a web_name, and first-match-wins would silently
    # add the wrong one (F-22).
    matches = [
        p for p in bootstrap.get('elements', [])
        if (p.get('web_name', '').lower() == player_name.lower() or
            f"{p.get('first_name', '')} {p.get('second_name', '')}".lower() == player_name.lower())
    ]

    if not matches:
        flash(f'Player "{player_name}" not found', 'error')
        return redirect(request.referrer or url_for('my_team.my_team'))
    if len(matches) > 1:
        flash(
            f'Multiple players match "{player_name}" — add from a player page instead.',
            'error'
        )
        return redirect(request.referrer or url_for('my_team.my_team'))
    player_id = matches[0]['id']

    # Add to watchlist
    watchlist = session.get('watchlist', [])
    if player_id not in watchlist:
        watchlist.append(player_id)
        session['watchlist'] = watchlist
        session.modified = True
        _persist_watchlist()
        flash(f'{player_name} added to watchlist', 'success')
    else:
        flash(f'{player_name} already in watchlist', 'info')

    return redirect(request.referrer or url_for('my_team.my_team'))


# =============================================================================
# TEAM SCORING API ENDPOINTS
# =============================================================================

@my_team_bp.route('/api/team-score')
def api_team_score():
    """
    API: Get Fanap Team Score for connected team.

    Query Parameters:
        horizon: Number of gameweeks to project (default: 5, range: 3-8)

    Returns:
        JSON with score, breakdown, and insights
    """
    team_id = session.get('fpl_team_id')
    if not team_id:
        return jsonify({'error': 'No team connected. Please connect your team first.'}), 401

    horizon = request.args.get('horizon', 5, type=int)
    horizon = min(max(horizon, 3), 8)  # Clamp 3-8

    try:
        from services.team_scoring import get_team_scoring_service
        scoring_service = get_team_scoring_service()
        result = scoring_service.compute_fanap_team_score(
            team_id=team_id,
            horizon_gws=horizon
        )

        return jsonify({
            'score': result.score,
            'grade': result.grade,
            'breakdown': {
                'squad_strength': {
                    'score': result.squad_strength.score,
                    'weight': 40,
                    'total_xp': result.squad_strength.total_xp,
                    'starting_xi_xp': result.squad_strength.starting_xi_xp,
                    'bench_xp': result.squad_strength.bench_xp,
                    'xp_per_gw': result.squad_strength.xp_per_gw,
                    'avg_fixture_difficulty': result.squad_strength.avg_fixture_difficulty,
                },
                'structure': {
                    'score': result.structure.score,
                    'weight': 25,
                    'efficiency': result.structure.efficiency_score,
                    'bench': result.structure.bench_score,
                    'premium': result.structure.premium_score,
                    'points_per_million': result.structure.points_per_million,
                    'bench_total_points': result.structure.bench_total_points,
                    'num_premiums': result.structure.num_premiums,
                },
                'risk': {
                    'score': result.risk.score,
                    'weight': 15,
                    'injury_risk_count': result.risk.injury_risk_count,
                    'max_club_stack': result.risk.max_club_stack,
                    'differential_count': result.risk.differential_count,
                    'flags': result.risk.flags,
                },
                'optionality': {
                    'score': result.optionality.score,
                    'weight': 20,
                    'free_transfers': result.optionality.free_transfers,
                    'bank_value': result.optionality.bank_value,
                    'affordable_template_count': result.optionality.affordable_template_count,
                    'available_chips': result.optionality.available_chips,
                    'note': result.optionality.note,
                },
            },
            'insights': [
                {
                    'category': i.category,
                    'severity': i.severity.value,
                    'message': i.message,
                    'action': i.action,
                }
                for i in result.insights
            ],
            'meta': {
                'team_id': result.team_id,
                'gameweek': result.gameweek,
                'horizon_gws': result.horizon_gws,
                'calculated_at': result.calculated_at,
            }
        })

    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    except Exception as e:
        logger.error(f"Error calculating team score: {e}")
        return jsonify({'error': 'Failed to calculate team score'}), 500


@my_team_bp.route('/api/team-score/<int:team_id>')
def api_team_score_by_id(team_id):
    """
    API: Get Fanap Team Score for any team by ID.

    Path Parameters:
        team_id: FPL team ID

    Query Parameters:
        horizon: Number of gameweeks to project (default: 5, range: 3-8)

    Returns:
        JSON with score, breakdown, and insights
    """
    # Cross-team scoring is compute-heavy and enumerable by sequential id —
    # rate-limit per client to stop bulk scraping (F-12).
    from services.rate_limit import enforce
    allowed, retry_after = enforce(
        'team_score_by_id', _client_ip(), [(10, 60), (60, 3600)]
    )
    if not allowed:
        resp = jsonify({'error': 'Too many requests'})
        resp.status_code = 429
        resp.headers['Retry-After'] = str(max(retry_after, 1))
        return resp

    horizon = request.args.get('horizon', 5, type=int)
    horizon = min(max(horizon, 3), 8)

    try:
        from services.team_scoring import get_team_scoring_service
        scoring_service = get_team_scoring_service()
        result = scoring_service.compute_fanap_team_score(
            team_id=team_id,
            horizon_gws=horizon
        )

        return jsonify({
            'score': result.score,
            'grade': result.grade,
            'breakdown': {
                'squad_strength': {
                    'score': result.squad_strength.score,
                    'weight': 40,
                    'total_xp': result.squad_strength.total_xp,
                    'starting_xi_xp': result.squad_strength.starting_xi_xp,
                    'bench_xp': result.squad_strength.bench_xp,
                    'xp_per_gw': result.squad_strength.xp_per_gw,
                    'avg_fixture_difficulty': result.squad_strength.avg_fixture_difficulty,
                },
                'structure': {
                    'score': result.structure.score,
                    'weight': 25,
                    'efficiency': result.structure.efficiency_score,
                    'bench': result.structure.bench_score,
                    'premium': result.structure.premium_score,
                    'points_per_million': result.structure.points_per_million,
                    'bench_total_points': result.structure.bench_total_points,
                    'num_premiums': result.structure.num_premiums,
                },
                'risk': {
                    'score': result.risk.score,
                    'weight': 15,
                    'injury_risk_count': result.risk.injury_risk_count,
                    'max_club_stack': result.risk.max_club_stack,
                    'differential_count': result.risk.differential_count,
                    'flags': result.risk.flags,
                },
                'optionality': {
                    'score': result.optionality.score,
                    'weight': 20,
                    'free_transfers': result.optionality.free_transfers,
                    'bank_value': result.optionality.bank_value,
                    'affordable_template_count': result.optionality.affordable_template_count,
                    'available_chips': result.optionality.available_chips,
                    'note': result.optionality.note,
                },
            },
            'insights': [
                {
                    'category': i.category,
                    'severity': i.severity.value,
                    'message': i.message,
                    'action': i.action,
                }
                for i in result.insights
            ],
            'meta': {
                'team_id': result.team_id,
                'gameweek': result.gameweek,
                'horizon_gws': result.horizon_gws,
                'calculated_at': result.calculated_at,
            }
        })

    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    except Exception as e:
        logger.error(f"Error calculating team score for {team_id}: {e}")
        return jsonify({'error': 'Failed to calculate team score'}), 500


@my_team_bp.route('/api/fpl-status')
def fpl_status():
    if not session.get('fpl_team_id'):
        return jsonify({'connected': False})
    try:
        client = get_authenticated_client()
        if not client:
            return jsonify({'connected': False, 'reason': 'no_jwt'})
        info = client.get_team_info(session['fpl_team_id'])
        if info:
            session.pop('fpl_auth_failed', None)
            return jsonify({'connected': True})
        raise ValueError('Empty response')
    except Exception:
        # Normal when the stored JWT expires — info, not a fault.
        logger.info("FPL auth check failed; marking session auth_expired", exc_info=True)
        session['fpl_auth_failed'] = True
        return jsonify({'connected': False, 'reason': 'auth_expired'})
