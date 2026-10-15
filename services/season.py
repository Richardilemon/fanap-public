"""Single source of truth for the active FPL season and live-gameweek state.

FPL recycles `player_id` every season, so the season string is part of every
season-scoped DB join (see tests/test_season_scoping.py). The ingestion side
derives the season dynamically from the calendar via
`scripts.utils.infer_season.infer_season`; this module gives the *read* side the
same behaviour, plus an explicit `FPL_SEASON` override used to pin the season at
the documented rollover cutover (set `FPL_SEASON=2026-27`, redeploy).

It also centralises the "what is the live gameweek" logic that was previously
duplicated across scripts/fpl_api_client.py, services/team_scoring.py and
routes/my_team.py, including the offseason gap (season finished, next one not
yet live) where there is no current gameweek at all.
"""
import os
from typing import Dict, List, Optional, Tuple

from scripts.utils.infer_season import infer_season


# Provisional 26/27 Premier League kickoff, used for the off-season countdown on
# the landing page (there is no FPL "next GW" deadline to count down to during the
# summer gap). TBD until the FPL API publishes 26/27 fixtures — the daily rollover
# watcher will flag that. Override without a redeploy via `SEASON_KICKOFF_ISO`, and
# harden the default here once real fixtures land.
_DEFAULT_SEASON_KICKOFF_ISO = '2026-08-21T11:30:00Z'


def get_season_kickoff_iso() -> str:
    """Return the upcoming-season kickoff as an ISO-8601 UTC string.

    Honours the `SEASON_KICKOFF_ISO` env override (set it the moment the real
    26/27 fixture date is known) and otherwise returns the provisional default.
    """
    override = os.getenv('SEASON_KICKOFF_ISO')
    if override and override.strip():
        return override.strip()
    return _DEFAULT_SEASON_KICKOFF_ISO


def get_current_season() -> str:
    """Return the active FPL season string, e.g. '2025-26'.

    Honours the `FPL_SEASON` env var (the rollover cutover switch) and falls
    back to the calendar-based `infer_season()` used by the ingestion pipeline.
    """
    override = os.getenv('FPL_SEASON')
    if override and override.strip():
        return override.strip()
    return infer_season()


def resolve_current_gameweek(bootstrap: Dict) -> Tuple[Optional[int], bool]:
    """Resolve the working gameweek from a bootstrap-static payload.

    Returns ``(gameweek, is_live)``:
    - the ``is_current`` event that has not finished, when one exists;
    - otherwise the ``is_next`` event (covers the window where a finished GW
      stays ``is_current`` until bootstrap updates, and preseason before GW1);
    - ``(None, False)`` when neither resolves (offseason gap).

    ``is_live`` is False only when no gameweek can be resolved.
    """
    events = (bootstrap or {}).get('events') or []

    current = next(
        (e['id'] for e in events if e.get('is_current') and not e.get('finished')),
        None,
    )
    if current is not None:
        return current, True

    nxt = next((e['id'] for e in events if e.get('is_next')), None)
    if nxt is not None:
        return nxt, True

    return None, False


def stats_gameweeks_to_load(bootstrap: Dict) -> Tuple[Optional[int], List[int]]:
    """Return ``(required_gw, gameweeks)`` for the player-stats ETL.

    ``resolve_current_gameweek`` answers "which GW are managers working on" and
    jumps to ``is_next`` once a GW finishes — the wrong target for *results*.
    Stats ingestion instead needs:
    - the most recently finished GW (``required_gw``), re-loaded every run so its
      final numbers (confirmed bonus, late corrections) replace any partial rows
      captured while it was in progress; and
    - the in-progress GW, if one is live, for up-to-date partial numbers.

    ``required_gw`` is None before any GW has finished; an empty result for the
    in-progress GW is normal (deadline passed, no match played yet).
    """
    events = (bootstrap or {}).get('events') or []

    finished = [e['id'] for e in events if e.get('finished')]
    required = max(finished) if finished else None

    gameweeks = [required] if required is not None else []
    in_progress = next(
        (e['id'] for e in events if e.get('is_current') and not e.get('finished')),
        None,
    )
    if in_progress is not None and in_progress not in gameweeks:
        gameweeks.append(in_progress)

    return required, gameweeks


def is_offseason(bootstrap: Dict) -> bool:
    """True when there is no live gameweek to act on.

    Covers both ends of the gap: the season is over (every event finished) and
    preseason before fixtures publish (no current/next event resolves). When
    True, live features (team picks, scoring) should show a "new season hasn't
    started" state rather than fetching against a bogus gameweek.
    """
    events = (bootstrap or {}).get('events') or []
    if not events:
        return True

    _, is_live = resolve_current_gameweek(bootstrap)
    if not is_live:
        return True

    # Season fully concluded: every event finished and none flagged as next.
    if all(e.get('finished') for e in events):
        return True

    return False
