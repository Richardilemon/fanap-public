"""Promotion rule from docs/model_decisions.md D3, as scripts/compare_models.py applies it."""
from scripts import compare_models as c

CH, X = 'ppg_x_fdr', 'xg_minutes_v1'


def _gw(gw, champ_err, chal_err, n=40, champ_top=(10.0, 6), chal_top=(10.0, 6)):
    """n played players; actual 5 each; champion off by champ_err, challenger by chal_err
    (alternating sign so the noise isn't constant). Plus one top pick per model."""
    rows = []
    for pid in range(n):
        s = 1 if pid % 2 else -1
        jitter = (pid % 5) * 0.1
        rows.append({'gameweek': gw, 'player_id': pid, 'prediction_method': CH,
                     'benchmark': 5 + s * (champ_err + jitter), 'actual_points': 5, 'minutes': 90})
        rows.append({'gameweek': gw, 'player_id': pid, 'prediction_method': X,
                     'benchmark': 5 + s * (chal_err + jitter), 'actual_points': 5, 'minutes': 90})
    for method, (bench, pts) in ((CH, champ_top), (X, chal_top)):
        rows.append({'gameweek': gw, 'player_id': 1000 + (method == X), 'prediction_method': method,
                     'benchmark': bench, 'actual_points': pts, 'minutes': 90})
    return rows


def test_clear_winner_passes():
    rows = sum((_gw(g, 2.0, 1.0) for g in range(10, 16)), [])
    r = c.evaluate(rows, X)
    assert r['gws'] == [10, 11, 12, 13, 14, 15]
    assert r['gw_wins'] == 6 and r['p'] < 0.05 and r['verdict'] == 'PASS'


def test_worse_challenger_fails():
    rows = sum((_gw(g, 1.0, 2.0) for g in range(10, 16)), [])
    assert c.evaluate(rows, X)['verdict'] == 'FAIL'


def test_only_three_gw_wins_fails_even_if_overall_better():
    rows = sum((_gw(g, 3.0, 1.0) for g in range(10, 13)), [])
    rows += sum((_gw(g, 1.0, 1.1) for g in range(13, 16)), [])
    r = c.evaluate(rows, X)
    assert r['gw_wins'] == 3 and r['verdict'] == 'FAIL'


def test_much_worse_captain_picks_fail():
    rows = sum((_gw(g, 2.0, 1.0, champ_top=(10.0, 12), chal_top=(10.0, 2)) for g in range(10, 16)), [])
    r = c.evaluate(rows, X)
    assert r['captain_diff'] == -10 and r['verdict'] == 'FAIL'


def test_missing_gameweek_extends_window_then_pends_then_fails():
    rows = sum((_gw(g, 2.0, 1.0) for g in (10, 11, 13, 14)), [])
    assert c.evaluate(rows, X)['verdict'].startswith('PENDING')
    rows += [r for r in _gw(17, 2.0, 1.0) if r['prediction_method'] == CH]  # GW17 scored, challenger missing
    assert c.evaluate(rows, X)['verdict'].startswith('FAIL')
    rows = sum((_gw(g, 2.0, 1.0) for g in (10, 11, 13, 14, 16, 17)), [])
    assert c.evaluate(rows, X)['gws'] == [10, 11, 13, 14, 16, 17]


def test_gameweeks_before_the_window_are_ignored_and_non_players_excluded():
    rows = _gw(9, 0.0, 9.0) + sum((_gw(g, 2.0, 1.0) for g in range(10, 16)), [])
    rows.append({'gameweek': 10, 'player_id': 500, 'prediction_method': CH, 'benchmark': 5,
                 'actual_points': 0, 'minutes': 0})
    rows.append({'gameweek': 10, 'player_id': 500, 'prediction_method': X, 'benchmark': 50,
                 'actual_points': 0, 'minutes': 0})
    r = c.evaluate(rows, X)
    assert r['gws'][0] == 10 and r['per_gw'][0]['n'] == 40 and r['verdict'] == 'PASS'


def test_ep_next_is_reported_but_not_promotable():
    rows = []
    for g in range(10, 16):
        rows += [dict(r, prediction_method='fpl_ep_next' if r['prediction_method'] == X else CH)
                 for r in _gw(g, 2.0, 1.0)]
    r = c.evaluate(rows, 'fpl_ep_next')
    assert r['promotable'] is False
    assert 'not promotable' in c.format_report('2026-27', [r])


# --- D6: xg_minutes_v2, window GW16-21, top 5 picks ---------------------------

V2 = 'xg_minutes_v2'


def _v2_gw(gw, chal_top5_pts, champ_top5_pts=6):
    """Accurate challenger (err 1 vs 2) plus five top picks per model, each
    scoring the given points; the challenger's single top pick scores 0."""
    rows = [dict(r, prediction_method=V2 if r['prediction_method'] == X else CH)
            for r in _gw(gw, 2.0, 1.0) if r['player_id'] < 1000]
    for method, pts in ((CH, champ_top5_pts), (V2, chal_top5_pts)):
        for i in range(5):
            top_pts = 0 if (method == V2 and i == 0) else pts
            rows.append({'gameweek': gw, 'player_id': 2000 + 10 * (method == V2) + i,
                         'prediction_method': method, 'benchmark': 20 - i,
                         'actual_points': top_pts, 'minutes': 90})
    return rows


def test_d6_judges_v2_on_gw16_to_21_only():
    rows = sum((_v2_gw(g, 8) for g in range(10, 22)), [])
    r = c.evaluate(rows, V2, rule=c.RULE_D6)
    assert r['gws'] == [16, 17, 18, 19, 20, 21] and r['promotable']


def test_d6_uses_top5_not_single_top_pick():
    # Top pick always 0 (D3 measure would fail), top-5 mean 6.4 vs 6: passes.
    rows = sum((_v2_gw(g, 8) for g in range(16, 22)), [])
    r = c.evaluate(rows, V2, rule=c.RULE_D6)
    assert abs(r['captain_diff'] - 0.4) < 1e-9 and r['top1_diff'] == -6 and r['verdict'] == 'PASS'


def test_d6_fails_when_top5_more_than_half_a_point_worse():
    # top-5 mean (0 + 4*6.25)/5 = 5.0 vs 6: -1.0
    rows = sum((_v2_gw(g, 6.25) for g in range(16, 22)), [])
    r = c.evaluate(rows, V2, rule=c.RULE_D6)
    assert abs(r['captain_diff'] + 1.0) < 1e-9 and r['verdict'] == 'FAIL'


def test_d3_rule_unchanged_for_v1():
    assert c.RULE['first_gw'] == 10 and c.RULE['top_k'] == 1 and c.RULE['captain_tolerance'] == 1.0
