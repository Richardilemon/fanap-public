"""
GW1 squad optimiser — a true integer program (PuLP/CBC) that picks the optimal
15-player £100.0m FPL squad maximising the starting XI's predicted points, under
all FPL constraints. Objective reuses the prediction model's per-player formula
(form x FDR multiplier x price-tier multiplier x availability).

Pure / no Flask / no DB writes, so it's unit-testable. PuLP is pure-Python and
bundles the CBC solver (no system libraries).
"""
import logging

from services.prediction_feedback import get_fdr_multiplier, get_price_tier_multiplier

logger = logging.getLogger(__name__)

# FPL squad composition + valid-formation bounds
SQUAD_COMP = {1: 2, 2: 5, 3: 5, 4: 3}        # GK, DEF, MID, FWD in the 15
START_BOUNDS = {1: (1, 1), 2: (3, 5), 3: (2, 5), 4: (1, 3)}  # valid XI per position
_POS_NAME = {1: 'GK', 2: 'DEF', 3: 'MID', 4: 'FWD'}
_UNAVAILABLE = {'i', 's', 'u'}
_OWNERSHIP_WEIGHT = 0.35                      # how hard the template/diff toggle tilts


def _next_fdr_by_team(fdr_matrix) -> dict:
    """team_id -> difficulty of its earliest upcoming fixture (or 3 = neutral)."""
    out = {}
    for t in (fdr_matrix or {}).get('teams', []) or []:
        fixtures = t.get('fixtures') or []
        if fixtures:
            out[t.get('team_id')] = fixtures[0].get('difficulty', 3)
    return out


def build_player_pool(bootstrap: dict, fdr_matrix=None) -> list:
    """Assemble the candidate pool with a predicted-points value per player."""
    teams = {t['id']: t for t in (bootstrap or {}).get('teams', [])}
    next_fdr = _next_fdr_by_team(fdr_matrix)
    pool = []
    for e in (bootstrap or {}).get('elements', []):
        if e.get('status', 'a') in _UNAVAILABLE:
            continue
        chance = e.get('chance_of_playing_next_round')
        if chance is not None and chance < 25:
            continue
        avail = 1.0 if chance is None else chance / 100.0

        price = (e.get('now_cost', 0) or 0) / 10.0
        form = float(e.get('form', 0) or 0)
        # Objective base, with fallbacks so the builder always has signal:
        #   form        — live, in-season;
        #   ep_next     — FPL's pre-season projection (form AND PPG reset to 0 when
        #                 the new-season bootstrap publishes, before any games);
        #   PPG         — last season's points-per-game (deep off-season).
        base = (form
                or float(e.get('ep_next', 0) or 0)
                or float(e.get('points_per_game', 0) or 0))
        fdr = next_fdr.get(e.get('team'), 3)   # neutral in the off-season (no fixtures)
        pred = base * get_fdr_multiplier(fdr) * get_price_tier_multiplier(price) * avail

        pool.append({
            'id': e['id'],
            'name': e.get('web_name', '?'),
            'team': e.get('team'),
            'team_short': teams.get(e.get('team'), {}).get('short_name', '???'),
            'element_type': e.get('element_type'),
            'price': round(price, 1),
            'form': form,
            'ownership': float(e.get('selected_by_percent', 0) or 0),
            'pred': round(pred, 2),
        })
    return pool


def _effective_pred(p: dict, mode: str) -> float:
    """Tilt predicted points by ownership for the template/differential toggle."""
    own = p['ownership'] / 100.0
    if mode == 'differential':
        return p['pred'] * (1 + _OWNERSHIP_WEIGHT * (1 - own))
    return p['pred'] * (1 + _OWNERSHIP_WEIGHT * own)   # 'template' (default)


def optimise_gw1_squad(pool: list, budget: float = 100.0, mode: str = 'template'):
    """Solve for the optimal squad. Returns a dict, or None if infeasible."""
    import pulp

    prob = pulp.LpProblem('gw1_squad', pulp.LpMaximize)
    squad = {p['id']: pulp.LpVariable(f"sq_{p['id']}", cat='Binary') for p in pool}
    start = {p['id']: pulp.LpVariable(f"st_{p['id']}", cat='Binary') for p in pool}
    by_id = {p['id']: p for p in pool}

    # Objective: only the starting XI scores → the solver benches cheap fillers.
    prob += pulp.lpSum(_effective_pred(by_id[i], mode) * start[i] for i in squad)

    # A starter must be in the squad.
    for i in squad:
        prob += start[i] <= squad[i]

    # Squad composition (the 15) + starting-XI / formation bounds.
    for pos, n in SQUAD_COMP.items():
        ids = [p['id'] for p in pool if p['element_type'] == pos]
        prob += pulp.lpSum(squad[i] for i in ids) == n
        lo, hi = START_BOUNDS[pos]
        prob += pulp.lpSum(start[i] for i in ids) >= lo
        prob += pulp.lpSum(start[i] for i in ids) <= hi
    prob += pulp.lpSum(start.values()) == 11
    prob += pulp.lpSum(squad.values()) == 15

    # Budget (£100.0m over the 15) + max 3 per club.
    prob += pulp.lpSum(by_id[i]['price'] * squad[i] for i in squad) <= budget
    clubs = {p['team'] for p in pool}
    for c in clubs:
        ids = [p['id'] for p in pool if p['team'] == c]
        prob += pulp.lpSum(squad[i] for i in ids) <= 3

    status = prob.solve(pulp.PULP_CBC_CMD(msg=0))
    if pulp.LpStatus[status] != 'Optimal':
        logger.warning('squad optimise: %s', pulp.LpStatus[status])
        return None

    chosen = [by_id[i] for i in squad if squad[i].value() == 1]
    starters = [p for p in chosen if start[p['id']].value() == 1]
    bench = [p for p in chosen if start[p['id']].value() != 1]
    counts = {pos: sum(1 for p in starters if p['element_type'] == pos) for pos in SQUAD_COMP}
    formation = f"{counts[2]}-{counts[3]}-{counts[4]}"
    captain = max(starters, key=lambda p: p['pred']) if starters else None

    pos_order = {1: 0, 2: 1, 3: 2, 4: 3}
    starters.sort(key=lambda p: (pos_order[p['element_type']], -p['pred']))
    bench.sort(key=lambda p: (pos_order[p['element_type']], -p['pred']))

    return {
        'mode': mode,
        'formation': formation,
        'starters': starters,
        'bench': bench,
        'total_xp': round(sum(p['pred'] for p in starters), 1),
        'total_cost': round(sum(p['price'] for p in chosen), 1),
        'avg_ownership': round(sum(p['ownership'] for p in chosen) / len(chosen), 1) if chosen else 0,
        'captain_name': captain['name'] if captain else '',
    }
