"""
Lineup & chip advice engine.

Pure functions (no Flask, no DB beyond the FDR multiplier lookup) that power
the My Team page's recommendations: per-player point prediction, optimal-XI
selection, chip timing, and the Free Hit / Wildcard squad builder.

Extracted from routes/my_team.py; behavior is pinned by
tests/test_lineup_optimizer.py.
"""
from services.prediction_feedback import get_fdr_multiplier


def predict_player_pts(player, team_fixtures_map):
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


def compute_optimal_lineup(all_squad, current_starting_ids):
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


def compute_chip_recommendations(chips, all_squad, fdr_matrix, team_fixtures_map):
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


def detect_gw_scenario(fdr_matrix, target_gw):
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


def build_player_pool(bootstrap, teams_map):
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


def score_player_freehit(player, fdr_matrix, target_gw, scenario):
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


def score_player_wildcard(player, fdr_matrix, next_5_gws):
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


def greedy_squad(player_pool, budget, n_def, n_mid, n_fwd, score_fn, bench_mode):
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


def optimise_chip_squad(player_pool, budget, score_fn, bench_mode,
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
        result = greedy_squad(player_pool, budget, n_def, n_mid, n_fwd, score_fn, bench_mode)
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
