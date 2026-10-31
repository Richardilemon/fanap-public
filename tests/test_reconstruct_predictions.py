# tests/test_reconstruct_predictions.py
from datetime import datetime, timedelta, timezone

import pytest

from scripts import reconstruct_predictions as R

DL = datetime(2026, 9, 12, 10, 0, tzinfo=timezone.utc)
FIX = {101: {'team_h': 1, 'team_a': 2, 'team_h_difficulty': 2, 'team_a_difficulty': 4},
       102: {'team_h': 3, 'team_a': 1, 'team_h_difficulty': 3, 'team_a_difficulty': 5}}


def row(days_before, pts, rnd=3, fixture=101, home=True, value=75):
    ko = (DL - timedelta(days=days_before)).strftime('%Y-%m-%dT%H:%M:%SZ')
    return {'round': rnd, 'kickoff_time': ko, 'total_points': pts, 'fixture': fixture,
            'was_home': home, 'value': value}


def test_form_uses_30_day_window_before_deadline():
    hist = [row(40, 20, rnd=1), row(20, 6, rnd=2), row(6, 3, rnd=3), row(-2, 15, rnd=4)]
    assert R.form_as_of(hist, DL) == 4.5


def test_form_zero_without_matches():
    assert R.form_as_of([], DL) == 0.0


def test_gw_inputs_take_club_from_history_not_bootstrap():
    # away at fixture 102 -> player's club is team_a (1), difficulty team_a_difficulty
    price, fdrs = R.gw_inputs([row(-1, 0, rnd=4, fixture=102, home=False, value=81)], 4, FIX)
    assert price == 8.1 and fdrs == [5]


def test_gw_inputs_double_and_blank():
    hist = [row(-1, 0, rnd=4, fixture=101), row(-3, 0, rnd=4, fixture=102, home=False)]
    assert R.gw_inputs(hist, 4, FIX)[1] == [2, 5]
    assert R.gw_inputs(hist, 5, FIX) is None


def test_infer_multipliers_from_live_rows():
    live = [
        {'form_value': 5.0, 'price': 7.0, 'next_fixture_fdr': 2, 'fdr_multiplier': 1.2,
         'predicted_points': 6.0, 'is_dgw': False},
        {'form_value': 4.0, 'price': 12.0, 'next_fixture_fdr': 4, 'fdr_multiplier': 0.8,
         'predicted_points': 2.88, 'is_dgw': False},
    ]
    fdr, price = R.infer_multipliers(live)
    assert fdr(1) == 1.2 and fdr(5) == 0.8 and fdr(3) == 1.0      # medium -> default
    assert price(7.0) == pytest.approx(1.0) and price(12.0) == pytest.approx(0.9)


def test_compare_gate():
    live = {i: float(i) for i in range(1, 41)}
    assert R.compare(dict(live), live)['passed']
    off = {i: v + (3 if i % 2 else -3) for i, v in live.items()}
    res = R.compare(off, live)
    assert not res['passed'] and res['mad'] == pytest.approx(3.0)


def test_compare_gate_fails_on_missing_players():
    live = {i: float(i) for i in range(1, 41)}
    rebuilt = {i: v for i, v in live.items() if i > 3}      # identical on common set, 3 missing
    res = R.compare(rebuilt, live)
    assert res['only_live'] == 3 and res['mad'] == 0 and not res['passed']


def test_rebuild_gw_single_double_and_skips():
    # Hand-computed with fdr {2: 1.3, 5: 0.6}, price mult 1.0, GW4, deadline DL:
    #   single: form 6.0, fdr 2          -> 6 * 1.3                       = 7.8
    #   DGW:    form 4.0, fdrs [2, 5]    -> (4*1.3 + 4*0.6) * (1+0.85)/2  = 7.6 * 0.925 = 7.03
    fdr = {2: 1.3, 3: 1.0, 4: 0.75, 5: 0.6}.get
    hist = {
        1: [row(10, 6, rnd=3), row(-1, 0, rnd=4, fixture=101)],
        2: [row(10, 4, rnd=3), row(-1, 0, rnd=4, fixture=101),
            row(-3, 0, rnd=4, fixture=102, home=False)],
        3: [row(10, 0, rnd=3), row(-1, 0, rnd=4, fixture=101)],   # form 0 -> no prediction
        4: [row(10, 5, rnd=3)],                                    # no GW4 row -> absent
    }
    out = R.rebuild_gw(hist, {}, 4, DL, FIX, fdr, lambda p: 1.0)
    assert out == {1: 7.8, 2: 7.03}
