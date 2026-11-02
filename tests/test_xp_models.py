"""Challenger xP models (docs/model_decisions.md D3). Pure functions, no I/O."""
from datetime import datetime, timezone

import pytest

from services import xp_models as m

DEADLINE = datetime(2026, 10, 2, 17, 30, tzinfo=timezone.utc)

# Two teams; fixture 1 already played (team 1 home vs team 2), fixture 2 is the target GW.
FIXTURES = [
    {'id': 1, 'event': 1, 'team_h': 1, 'team_a': 2},
    {'id': 2, 'event': 2, 'team_h': 2, 'team_a': 1},
]


def _row(fixture, home, opp, minutes, xg=0.0, xa=0.0, bonus=0, dc=0,
         kickoff='2026-09-26T14:00:00Z', rnd=1):
    return {'fixture': fixture, 'was_home': home, 'opponent_team': opp, 'minutes': minutes,
            'expected_goals': str(xg), 'expected_assists': str(xa), 'bonus': bonus,
            'defensive_contribution': dc, 'kickoff_time': kickoff, 'round': rnd}


def test_starter_forward_gets_attacking_points():
    hist = {10: [_row(1, True, 2, 90, xg=0.9, xa=0.2)],
            20: [_row(1, False, 1, 90)]}
    xp = m.xg_minutes_v1(hist, positions={10: 4, 20: 2}, teams={10: 1, 20: 2},
                         fixtures=FIXTURES, gw=2, deadline=DEADLINE)
    assert set(xp) == {10, 20}
    assert xp[10] > 2           # appearance points alone are 2 for a 90-minute starter
    quiet = {10: [_row(1, True, 2, 90, xg=0.1)], 20: hist[20]}
    assert m.xg_minutes_v1(quiet, {10: 4, 20: 2}, {10: 1, 20: 2}, FIXTURES, 2, DEADLINE)[10] < xp[10]


def test_player_who_stopped_playing_scores_near_zero():
    hist = {10: [_row(1, True, 2, 0)]}
    xp = m.xg_minutes_v1(hist, positions={10: 3}, teams={10: 1},
                         fixtures=FIXTURES, gw=2, deadline=DEADLINE)
    assert xp[10] == pytest.approx(0.0, abs=0.01)


def test_matches_after_the_deadline_are_ignored():
    late = _row(1, True, 2, 90, xg=3.0, kickoff='2026-10-03T14:00:00Z')
    early = _row(1, True, 2, 90, xg=0.1)
    a = m.xg_minutes_v1({10: [early]}, {10: 4}, {10: 1}, FIXTURES, 2, DEADLINE)
    b = m.xg_minutes_v1({10: [early, late]}, {10: 4}, {10: 1}, FIXTURES, 2, DEADLINE)
    assert a == b


def test_no_prediction_without_past_matches_or_fixture():
    hist = {10: [], 11: [_row(1, True, 2, 90)]}
    xp = m.xg_minutes_v1(hist, {10: 4, 11: 4}, {10: 1, 11: 3}, FIXTURES, 2, DEADLINE)
    assert xp == {}  # 10 has no history; 11's team (3) has no GW2 fixture


def test_double_gameweek_sums_fixtures():
    fixtures = FIXTURES + [{'id': 3, 'event': 2, 'team_h': 1, 'team_a': 2}]
    hist = {10: [_row(1, True, 2, 90, xg=0.5)]}
    single = m.xg_minutes_v1(hist, {10: 4}, {10: 1}, FIXTURES, 2, DEADLINE)[10]
    double = m.xg_minutes_v1(hist, {10: 4}, {10: 1}, fixtures, 2, DEADLINE)[10]
    assert double > 1.8 * single


def test_ep_next_reads_bootstrap_and_skips_blanks():
    boot = {'elements': [{'id': 1, 'ep_next': '6.3'}, {'id': 2, 'ep_next': None},
                         {'id': 3, 'ep_next': 'x'}, {'id': 4, 'ep_next': '0.0'}]}
    assert m.ep_next(boot) == {1: 6.3, 4: 0.0}


# --- scoring ------------------------------------------------------------------

LIVE = {1: {'total_points': 8, 'minutes': 90}, 2: {'total_points': 1, 'minutes': 0}}
BEFORE = datetime(2026, 10, 2, 12, 0)  # naive UTC, as stored


def _p(pid, method, pred, chance=None, at=BEFORE):
    return {'player_id': pid, 'prediction_method': method, 'predicted_points': pred,
            'chance_of_playing': chance, 'created_at': at}


def test_benchmark_applies_chance_to_fanap_models_only():
    assert m.benchmark('ppg_x_fdr', 6.0, 50) == 3.0
    assert m.benchmark('xg_minutes_v1', 6.0, None) == 6.0
    assert m.benchmark('fpl_ep_next', 6.0, 0) == 6.0


def test_score_rows_scores_each_method_against_live():
    rows = [_p(1, 'ppg_x_fdr', 5.0, 75), _p(1, 'fpl_ep_next', 6.0), _p(2, 'fpl_ep_next', 2.0),
            _p(3, 'fpl_ep_next', 4.0)]  # 3 absent from live: skipped
    scored, late = m.score_rows(rows, LIVE, DEADLINE)
    assert late == []
    assert sorted(scored) == [(1, 'fpl_ep_next', 6.0, 8, 90), (1, 'ppg_x_fdr', 3.75, 8, 90),
                              (2, 'fpl_ep_next', 2.0, 1, 0)]


def test_a_method_with_any_late_row_is_not_scored():
    late_at = datetime(2026, 10, 2, 17, 30)  # == deadline
    rows = [_p(1, 'xg_minutes_v1', 5.0), _p(2, 'xg_minutes_v1', 1.0, at=late_at),
            _p(1, 'ppg_x_fdr', 5.0)]
    scored, late = m.score_rows(rows, LIVE, DEADLINE)
    assert late == ['xg_minutes_v1']
    assert [s[1] for s in scored] == ['ppg_x_fdr']
