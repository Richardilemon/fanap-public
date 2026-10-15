"""Tests for the centralised season source of truth and offseason detection.

Covers `services.season` (env override + offseason resolver) and a regression
guard ensuring the read side no longer hardcodes a season string. See
docs/season_rollover.md for the cutover this protects.
"""
import os
import re

import pytest

from services.season import (
    get_current_season,
    resolve_current_gameweek,
    is_offseason,
    stats_gameweeks_to_load,
)
from scripts.utils.infer_season import infer_season

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# --------------------------------------------------------------------------- #
# get_current_season
# --------------------------------------------------------------------------- #

def test_env_override_wins(monkeypatch):
    monkeypatch.setenv('FPL_SEASON', '2026-27')
    assert get_current_season() == '2026-27'


def test_blank_env_falls_back_to_infer(monkeypatch):
    monkeypatch.setenv('FPL_SEASON', '   ')
    assert get_current_season() == infer_season()


def test_unset_env_falls_back_to_infer(monkeypatch):
    monkeypatch.delenv('FPL_SEASON', raising=False)
    assert get_current_season() == infer_season()


# --------------------------------------------------------------------------- #
# resolve_current_gameweek / is_offseason
# --------------------------------------------------------------------------- #

MID_SEASON = {'events': [{'id': 5, 'is_current': True, 'finished': False}]}
# A finished GW stays is_current until bootstrap updates; is_next is the worker.
FINISHED_AWAITING_NEXT = {'events': [
    {'id': 5, 'is_current': True, 'finished': True},
    {'id': 6, 'is_next': True, 'finished': False},
]}
END_OF_SEASON = {'events': [{'id': 38, 'is_current': True, 'finished': True}]}
PRESEASON = {'events': [{'id': 1, 'is_next': True, 'finished': False}]}
# New season has kicked off: GW1 is live. Rollover must resolve to 1, not stick
# on the old season's GW38.
NEW_SEASON_GW1_LIVE = {'events': [{'id': 1, 'is_current': True, 'finished': False}]}
EMPTY = {'events': []}


def test_resolve_mid_season():
    assert resolve_current_gameweek(MID_SEASON) == (5, True)
    assert is_offseason(MID_SEASON) is False


def test_resolve_finished_awaiting_next():
    assert resolve_current_gameweek(FINISHED_AWAITING_NEXT) == (6, True)
    assert is_offseason(FINISHED_AWAITING_NEXT) is False


def test_end_of_season_is_offseason():
    assert resolve_current_gameweek(END_OF_SEASON) == (None, False)
    assert is_offseason(END_OF_SEASON) is True


def test_preseason_is_live():
    # Once GW1 is flagged is_next, team selection is open — not offseason.
    assert resolve_current_gameweek(PRESEASON) == (1, True)
    assert is_offseason(PRESEASON) is False


def test_new_season_gw1_live_picks_up_cleanly():
    # Rollover guard: once 2026/27 GW1 goes live, the resolver must return 1 and
    # is_offseason must clear — no sticking on the prior season's final GW.
    assert resolve_current_gameweek(NEW_SEASON_GW1_LIVE) == (1, True)
    assert is_offseason(NEW_SEASON_GW1_LIVE) is False


def test_empty_bootstrap_is_offseason():
    assert resolve_current_gameweek(EMPTY) == (None, False)
    assert is_offseason(EMPTY) is True
    assert is_offseason({}) is True


# --------------------------------------------------------------------------- #
# stats_gameweeks_to_load — which GWs the ETL must (re)load player stats for
# --------------------------------------------------------------------------- #

# The 2026-27 GW5/GW6 regression: GW5 finished (still is_current), GW6 unplayed.
# The ETL used to target only GW6, loaded nothing, and never stored GW5's stats.
GW5_DONE_GW6_NEXT = {'events': [
    {'id': 4, 'finished': True},
    {'id': 5, 'is_current': True, 'finished': True},
    {'id': 6, 'is_next': True, 'finished': False},
]}
GW5_IN_PROGRESS = {'events': [
    {'id': 4, 'finished': True},
    {'id': 5, 'is_current': True, 'finished': False},
    {'id': 6, 'is_next': True, 'finished': False},
]}


def test_stats_gws_finished_gw_is_reloaded_not_next():
    assert stats_gameweeks_to_load(GW5_DONE_GW6_NEXT) == (5, [5])


def test_stats_gws_in_progress_also_reloads_last_finished():
    # Mid-GW loads are partial (no final bonus); the finished GW is re-loaded so
    # its final numbers land even if the previous run caught it in progress.
    assert stats_gameweeks_to_load(GW5_IN_PROGRESS) == (4, [4, 5])


def test_stats_gws_gw1_in_progress_has_nothing_required():
    assert stats_gameweeks_to_load(NEW_SEASON_GW1_LIVE) == (None, [1])


def test_stats_gws_preseason_and_empty():
    assert stats_gameweeks_to_load(PRESEASON) == (None, [])
    assert stats_gameweeks_to_load(EMPTY) == (None, [])
    assert stats_gameweeks_to_load({}) == (None, [])


# --------------------------------------------------------------------------- #
# Regression guard: no hardcoded season literals on the read side
# --------------------------------------------------------------------------- #

_SEASON_LITERAL = re.compile(r"""['"]20\d\d-\d\d['"]""")
SCAN_DIRS = ['routes', 'services']


def _iter_lines():
    for d in SCAN_DIRS:
        base = os.path.join(PROJECT_ROOT, d)
        for root, _, files in os.walk(base):
            for fn in files:
                if not fn.endswith('.py'):
                    continue
                path = os.path.join(root, fn)
                rel = os.path.relpath(path, PROJECT_ROOT)
                with open(path) as f:
                    for i, line in enumerate(f, 1):
                        yield rel, i, line


def test_no_hardcoded_season_literals():
    """Season strings must come from get_current_season(), not literals.

    Allowed exceptions, marked explicitly:
    - lines tagged `season-pinned` (deliberately frozen snapshots)
    - services/season.py itself (docstring example of the format)
    """
    offenders = []
    for rel, lineno, line in _iter_lines():
        stripped = line.strip()
        # Ignore comment lines — only executable literals matter.
        if stripped.startswith('#'):
            continue
        # Drop any trailing inline comment before matching.
        code = line.split('#', 1)[0]
        if not _SEASON_LITERAL.search(code):
            continue
        if 'season-pinned' in line:
            continue
        if rel == os.path.join('services', 'season.py'):
            continue
        offenders.append(f"{rel}:{lineno}: {stripped}")

    assert not offenders, (
        "Hardcoded season literal(s) found — use "
        "services.season.get_current_season() or mark '# season-pinned':\n"
        + "\n".join(offenders)
    )
