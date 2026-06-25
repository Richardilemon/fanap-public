"""
Tests for the GW1 squad optimiser (PuLP ILP). Builds a synthetic player pool
big enough to be feasible and asserts every FPL constraint holds, plus that the
template/differential toggle tilts ownership. Skips if PuLP isn't installed.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

pytest.importorskip("pulp")
from services.squad_optimizer import SQUAD_COMP, START_BOUNDS, build_player_pool, optimise_gw1_squad


def test_objective_fallback_chain(monkeypatch):
    """form -> ep_next -> points_per_game, so the builder always has signal
    (the new-season bootstrap resets form AND PPG to 0 — ep_next must carry it)."""
    monkeypatch.setattr('services.squad_optimizer.get_fdr_multiplier', lambda f: 1.0)
    monkeypatch.setattr('services.squad_optimizer.get_price_tier_multiplier', lambda p: 1.0)
    bs = {'teams': [{'id': 1, 'short_name': 'AAA'}], 'elements': [
        {'id': 1, 'web_name': 'InSeason',  'team': 1, 'element_type': 3, 'now_cost': 70,
         'form': '5.0', 'ep_next': '9.0', 'points_per_game': '4.0', 'selected_by_percent': '10'},
        {'id': 2, 'web_name': 'PreSeason', 'team': 1, 'element_type': 3, 'now_cost': 70,
         'form': '0.0', 'ep_next': '7.5', 'points_per_game': '0.0', 'selected_by_percent': '10'},
        {'id': 3, 'web_name': 'DeepOff',   'team': 1, 'element_type': 3, 'now_cost': 70,
         'form': '0.0', 'ep_next': '0.0', 'points_per_game': '6.0', 'selected_by_percent': '10'},
    ]}
    pool = {p['id']: p for p in build_player_pool(bs, None)}
    assert pool[1]['pred'] == 5.0    # in-season: form wins
    assert pool[2]['pred'] == 7.5    # pre-season (form & PPG = 0): ep_next carries it
    assert pool[3]['pred'] == 6.0    # deep off-season: last-season PPG


def _pool():
    """Synthetic pool: enough players per position, spread across >5 clubs so the
    £100m + max-3-per-club constraints are satisfiable. Cheap high-form options
    exist so a valid £100m squad is always feasible."""
    pool = []
    pid = 1
    # 8 clubs x (3 GK, 6 DEF, 6 MID, 4 FWD) — plenty of room.
    for club in range(1, 9):
        for et, n in ((1, 3), (2, 6), (3, 6), (4, 4)):
            for j in range(n):
                price = 4.0 + (j % 5) * 1.5            # 4.0–10.0
                form = 1.0 + ((pid * 7) % 9) * 0.7     # spread of form
                own = (pid * 13) % 100                 # spread of ownership
                pool.append({
                    'id': pid, 'name': f'P{pid}', 'team': club, 'team_short': f'C{club}',
                    'element_type': et, 'price': round(price, 1), 'form': form,
                    'ownership': float(own), 'pred': round(form, 2),
                })
                pid += 1
    return pool


def _assert_valid(sq):
    assert sq is not None
    chosen = sq['starters'] + sq['bench']
    assert len(chosen) == 15 and len(sq['starters']) == 11 and len(sq['bench']) == 4
    # squad composition 2/5/5/3
    for pos, n in SQUAD_COMP.items():
        assert sum(1 for p in chosen if p['element_type'] == pos) == n
    # valid starting formation
    for pos, (lo, hi) in START_BOUNDS.items():
        c = sum(1 for p in sq['starters'] if p['element_type'] == pos)
        assert lo <= c <= hi
    # budget + max 3 per club
    assert sq['total_cost'] <= 100.0 + 1e-6
    clubs = {}
    for p in chosen:
        clubs[p['team']] = clubs.get(p['team'], 0) + 1
    assert max(clubs.values()) <= 3


def test_template_squad_is_valid():
    _assert_valid(optimise_gw1_squad(_pool(), budget=100.0, mode='template'))


def test_differential_squad_is_valid_and_lower_owned():
    pool = _pool()
    tmpl = optimise_gw1_squad(pool, mode='template')
    diff = optimise_gw1_squad(pool, mode='differential')
    _assert_valid(diff)
    # differential tilt should not produce a higher-owned squad than template
    assert diff['avg_ownership'] <= tmpl['avg_ownership']
