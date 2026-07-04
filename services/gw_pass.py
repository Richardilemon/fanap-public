"""
GW-anchored pass window logic.

A GW Pass binds to a specific gameweek N. Its access window is
    [max(purchase time, deadline(N) - PASS_LEAD_DAYS), deadline(N+1)]
so it always covers the planning run-up and every match of the chosen
gameweek, regardless of when it was bought. When the chosen GW is the last
one with a published deadline (e.g. GW38), the window ends
PASS_TAIL_DAYS after its own deadline instead.

Purchase is blocked when no upcoming deadline exists (off-season / before
fixtures publish) — see get_upcoming_gw_options returning [].
"""
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

from services.season import is_offseason

# Access opens up to this many days before the chosen GW's deadline.
PASS_LEAD_DAYS = 7
# Window end for the final listed GW (no next deadline to end at).
PASS_TAIL_DAYS = 8


def _parse_deadline(deadline_str: str) -> Optional[datetime]:
    if not deadline_str:
        return None
    try:
        return datetime.fromisoformat(deadline_str.replace('Z', '+00:00'))
    except ValueError:
        return None


def _upcoming_events(bootstrap: Dict) -> List[Dict]:
    """Events with a future deadline, sorted by gameweek."""
    now = datetime.now(timezone.utc)
    out = []
    for e in (bootstrap or {}).get('events') or []:
        dl = _parse_deadline(e.get('deadline_time'))
        if dl and dl > now:
            out.append({'gw': e['id'], 'deadline': dl})
    out.sort(key=lambda x: x['gw'])
    return out


def get_upcoming_gw_options(bootstrap: Dict, limit: int = 6) -> List[Dict]:
    """Purchasable gameweeks: [{'gw', 'deadline_iso', 'label'}], soonest first.

    Empty during the off-season gap — the pricing page disables the pass then.
    """
    if is_offseason(bootstrap):
        return []
    options = []
    for ev in _upcoming_events(bootstrap)[:limit]:
        options.append({
            'gw': ev['gw'],
            'deadline_iso': ev['deadline'].strftime('%Y-%m-%dT%H:%M:%SZ'),
            'label': f"GW {ev['gw']} — deadline {ev['deadline'].strftime('%a %d %b, %H:%M')} UTC",
        })
    return options


def resolve_pass_gw(bootstrap: Dict, requested_gw: Optional[int]) -> Optional[int]:
    """The gameweek a pass purchase binds to.

    The requested GW if it still has a future deadline; otherwise the next
    upcoming GW; None when nothing is purchasable (off-season).
    """
    if is_offseason(bootstrap):
        return None
    upcoming = _upcoming_events(bootstrap)
    if not upcoming:
        return None
    if requested_gw is not None and any(ev['gw'] == requested_gw for ev in upcoming):
        return requested_gw
    return upcoming[0]['gw']


def pass_window_for_gw(bootstrap: Dict, gw: int) -> Optional[Tuple[datetime, datetime]]:
    """(access_starts_at, expires_at) for a pass bound to `gw`.

    None when `gw` has no future deadline (already passed, unknown, or
    off-season) — callers fall back to resolve_pass_gw first.
    """
    upcoming = _upcoming_events(bootstrap)
    target = next((ev for ev in upcoming if ev['gw'] == gw), None)
    if target is None or is_offseason(bootstrap):
        return None

    now = datetime.now(timezone.utc)
    starts = max(now, target['deadline'] - timedelta(days=PASS_LEAD_DAYS))

    following = next((ev for ev in upcoming if ev['gw'] == gw + 1), None)
    if following:
        ends = following['deadline']
    else:
        ends = target['deadline'] + timedelta(days=PASS_TAIL_DAYS)

    return starts, ends
