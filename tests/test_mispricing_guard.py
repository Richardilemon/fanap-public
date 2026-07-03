"""Tests for the start-share-gated mispricing flag in intel/analyse.py.

Reproduces the Brooks/Chukwueze finding: the legacy flag ranked sub specialists
as elite because blended xGI/90 is inflated by short cameos. The fix ranks on
start-only xGI/90 and gates on a recent start-share guard.
"""
from intel import analyse
from intel.analyse import get_mispricing_candidates, full_name


# Fixture lookup that gives every player a neutral, valid fixture so the
# fixture-info branch never short-circuits.
FIX_LOOKUP = {}


def _player(pid, first, second, web, own, minutes):
    return {
        'id': pid, 'first_name': first, 'second_name': second, 'web_name': web,
        'now_cost': 55, 'selected_by_percent': str(own), 'minutes': minutes,
        'team': 1, 'expected_goal_involvements': 5.0,
    }


def _patch_fixture(monkeypatch):
    monkeypatch.setattr(
        analyse, 'get_player_fixture_info',
        lambda p, fl: {'primary_fdr': 2, 'fixtures_str': 'OPP(H)',
                       'is_dgw': False, 'has_fixture': True},
    )


def test_cameo_specialist_excluded_by_start_share(monkeypatch):
    """A high-xGI/90 player who rarely starts recently is dropped from the flag."""
    _patch_fixture(monkeypatch)

    # Brooks: elite start-only rate but started only 1 of last 6 -> share 0.17.
    brooks = _player(1, 'David', 'Brooks', 'Brooks', own=0.2, minutes=1164)
    # A genuine nailed starter: solid start-only rate, started all 6.
    starter = _player(2, 'Real', 'Starter', 'Starter', own=0.3, minutes=1500)
    # High-owned template players to push own_rank gaps for the differential.
    template = [_player(100 + i, 'Tmpl', f'P{i}', f'T{i}', own=40 - i, minutes=1600)
                for i in range(30)]

    split = {
        full_name(brooks): {'start_min': 872, 'start_xgi_per_90': 0.60, 'start_share': 1 / 6},
        full_name(starter): {'start_min': 1400, 'start_xgi_per_90': 0.55, 'start_share': 1.0},
    }
    for t in template:
        split[full_name(t)] = {'start_min': 1500, 'start_xgi_per_90': 0.10, 'start_share': 1.0}

    monkeypatch.setattr(analyse, 'get_start_split', lambda season, gw: split)

    out = get_mispricing_candidates([brooks, starter] + template, FIX_LOOKUP, gw=38, season='2025-26')
    flagged = {p['name'] for p in out}

    assert 'Brooks' not in flagged          # excluded by start-share guard
    assert 'Starter' in flagged             # genuine low-owned starter survives
    assert all(p['method'] == 'start_only' for p in out)


def test_low_start_minutes_excluded(monkeypatch):
    """A recent starter without enough cumulative start minutes is excluded."""
    _patch_fixture(monkeypatch)
    newbie = _player(1, 'New', 'Comer', 'Comer', own=0.2, minutes=400)
    split = {full_name(newbie): {'start_min': 200, 'start_xgi_per_90': 0.9, 'start_share': 1.0}}
    monkeypatch.setattr(analyse, 'get_start_split', lambda season, gw: split)

    out = get_mispricing_candidates([newbie], FIX_LOOKUP, gw=38, season='2025-26')
    assert out == []


def test_modest_rate_excluded_by_absolute_floor(monkeypatch):
    """A recent starter with a real but modest start-only xGI/90 (the Chukwueze
    case, ~0.28) clears the guards but is below the absolute output floor."""
    _patch_fixture(monkeypatch)
    chu = _player(1, 'Samuel', 'Chukwueze', 'Chukwueze', own=0.1, minutes=1067)
    template = [_player(100 + i, 'Tmpl', f'P{i}', f'T{i}', own=40 - i, minutes=1600)
                for i in range(30)]
    split = {full_name(chu): {'start_min': 745, 'start_xgi_per_90': 0.281, 'start_share': 0.5}}
    for t in template:
        split[full_name(t)] = {'start_min': 1500, 'start_xgi_per_90': 0.10, 'start_share': 1.0}
    monkeypatch.setattr(analyse, 'get_start_split', lambda season, gw: split)

    out = get_mispricing_candidates([chu] + template, FIX_LOOKUP, gw=38, season='2025-26')
    assert 'Chukwueze' not in {p['name'] for p in out}


def test_high_output_low_owned_surfaced(monkeypatch):
    """A genuinely elite-rate, barely-owned starter is the player we want flagged."""
    _patch_fixture(monkeypatch)
    gem = _player(1, 'Hidden', 'Gem', 'Gem', own=0.3, minutes=1400)
    template = [_player(100 + i, 'Tmpl', f'P{i}', f'T{i}', own=40 - i, minutes=1600)
                for i in range(30)]
    split = {full_name(gem): {'start_min': 1300, 'start_xgi_per_90': 0.70, 'start_share': 1.0}}
    for t in template:
        split[full_name(t)] = {'start_min': 1500, 'start_xgi_per_90': 0.10, 'start_share': 1.0}
    monkeypatch.setattr(analyse, 'get_start_split', lambda season, gw: split)

    out = get_mispricing_candidates([gem] + template, FIX_LOOKUP, gw=38, season='2025-26')
    assert 'Gem' in {p['name'] for p in out}


def test_falls_back_to_blended_without_gw(monkeypatch):
    """No GW context -> legacy blended ranking (minutes > 500), method flagged."""
    _patch_fixture(monkeypatch)
    # Differential: very low owned, high blended xGI/90.
    diff = _player(1, 'Diff', 'Erential', 'Diff', own=0.2, minutes=900)
    diff['expected_goal_involvements'] = 9.0
    template = [_player(100 + i, 'Tmpl', f'P{i}', f'T{i}', own=40 - i, minutes=1600)
                for i in range(30)]
    for t in template:
        t['expected_goal_involvements'] = 1.0

    out = get_mispricing_candidates([diff] + template, FIX_LOOKUP)  # no gw
    assert out and out[0]['method'] == 'blended_fallback'
