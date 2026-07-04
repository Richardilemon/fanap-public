"""
GW-anchored pass: window math, GW resolution, activation persistence, gating.

The pass binds to a gameweek N with window
    [max(now, deadline(N) - 7 days), deadline(N+1)]
(GW38 ends at deadline(38) + 8 days). Purchase is blocked off-season.
"""
from datetime import datetime, timedelta, timezone

import pytest

from services.gw_pass import (
    get_upcoming_gw_options,
    resolve_pass_gw,
    pass_window_for_gw,
)

NOW = datetime.now(timezone.utc)


def _iso(dt):
    return dt.strftime('%Y-%m-%dT%H:%M:%SZ')


def _bootstrap(deadlines, current=None, finished_through=0):
    """deadlines: {gw: datetime}. Marks events finished up to finished_through."""
    events = []
    gws = sorted(deadlines)
    for gw in gws:
        events.append({
            'id': gw,
            'deadline_time': _iso(deadlines[gw]),
            'finished': gw <= finished_through,
            'is_current': gw == current,
            'is_next': False,
        })
    # Flag is_next on the first unfinished, non-current event
    for e in events:
        if not e['finished'] and not e['is_current']:
            e['is_next'] = True
            break
    return {'events': events}


@pytest.fixture
def in_season():
    """GW29 finished, GW30 deadline in 3 days, then weekly through GW34."""
    deadlines = {gw: NOW + timedelta(days=3 + 7 * (gw - 30)) for gw in range(30, 35)}
    deadlines[29] = NOW - timedelta(days=4)
    return _bootstrap(deadlines, current=29, finished_through=29)


@pytest.fixture
def offseason():
    """Every event finished, nothing next — the summer gap."""
    deadlines = {gw: NOW - timedelta(days=30 * (39 - gw)) for gw in range(36, 39)}
    return _bootstrap(deadlines, finished_through=38)


# ---------------------------------------------------------------------------
# get_upcoming_gw_options
# ---------------------------------------------------------------------------

def test_options_list_upcoming_gws_with_deadlines(in_season):
    options = get_upcoming_gw_options(in_season)
    assert [o['gw'] for o in options] == [30, 31, 32, 33, 34]
    assert all(o['deadline_iso'] for o in options)
    assert 'GW 30' in options[0]['label']


def test_options_respect_limit(in_season):
    assert len(get_upcoming_gw_options(in_season, limit=2)) == 2


def test_options_empty_in_offseason(offseason):
    assert get_upcoming_gw_options(offseason) == []


# ---------------------------------------------------------------------------
# resolve_pass_gw
# ---------------------------------------------------------------------------

def test_resolve_defaults_to_next_upcoming_gw(in_season):
    assert resolve_pass_gw(in_season, None) == 30


def test_resolve_honours_valid_future_gw(in_season):
    assert resolve_pass_gw(in_season, 32) == 32


def test_resolve_falls_back_for_past_or_unknown_gw(in_season):
    assert resolve_pass_gw(in_season, 29) == 30   # deadline already passed
    assert resolve_pass_gw(in_season, 99) == 30   # not a real event


def test_resolve_none_in_offseason(offseason):
    assert resolve_pass_gw(offseason, None) is None
    assert resolve_pass_gw(offseason, 1) is None


# ---------------------------------------------------------------------------
# pass_window_for_gw
# ---------------------------------------------------------------------------

def test_window_close_deadline_starts_now_ends_next_deadline(in_season):
    # GW30 deadline is 3 days out (< 7), so access starts immediately.
    starts, ends = pass_window_for_gw(in_season, 30)
    assert starts <= NOW + timedelta(seconds=5)
    gw31_deadline = NOW + timedelta(days=10)
    assert abs((ends - gw31_deadline).total_seconds()) < 5


def test_window_future_gw_clamps_start_to_7_days_before_deadline(in_season):
    # GW32 deadline is 17 days out — buying now must NOT start access now.
    starts, ends = pass_window_for_gw(in_season, 32)
    gw32_deadline = NOW + timedelta(days=17)
    assert abs((starts - (gw32_deadline - timedelta(days=7))).total_seconds()) < 5
    assert starts > NOW + timedelta(days=9)


def test_window_last_listed_gw_gets_8_day_cap():
    # A season where GW38 is the chosen GW: no GW39 deadline exists.
    deadlines = {37: NOW + timedelta(days=2), 38: NOW + timedelta(days=9)}
    bs = _bootstrap(deadlines, current=None, finished_through=36)
    starts, ends = pass_window_for_gw(bs, 38)
    gw38_deadline = NOW + timedelta(days=9)
    assert abs((ends - (gw38_deadline + timedelta(days=8))).total_seconds()) < 5


def test_window_invalid_gw_returns_none(in_season, offseason):
    assert pass_window_for_gw(in_season, 29) is None
    assert pass_window_for_gw(offseason, 1) is None


# ---------------------------------------------------------------------------
# activate_gw_pass persistence + premium gating
# ---------------------------------------------------------------------------

@pytest.fixture
def sub_service(monkeypatch):
    from services.subscription_service import SubscriptionService
    svc = SubscriptionService()
    svc.created = []

    def fake_create(**kwargs):
        svc.created.append(kwargs)
        return 1

    monkeypatch.setattr(svc, 'create_subscription', fake_create, raising=False)
    return svc


def test_activate_binds_pass_to_gameweek(sub_service, in_season, monkeypatch):
    import services.subscription_service as ss
    monkeypatch.setattr(ss, '_fetch_bootstrap', lambda: in_season)

    sub_service.activate_gw_pass(42, 'polar', gameweek=32)

    assert len(sub_service.created) == 1
    kw = sub_service.created[0]
    assert kw['gw_pass_gameweek'] == 32
    gw32_deadline = NOW + timedelta(days=17)
    assert abs((kw['access_starts_at'] - (gw32_deadline - timedelta(days=7))).total_seconds()) < 10
    assert abs((kw['expires_at_override'] - (NOW + timedelta(days=24))).total_seconds()) < 10


def test_activate_defaults_to_next_gw_when_none_requested(sub_service, in_season, monkeypatch):
    import services.subscription_service as ss
    monkeypatch.setattr(ss, '_fetch_bootstrap', lambda: in_season)

    sub_service.activate_gw_pass(42, 'polar')

    kw = sub_service.created[0]
    assert kw['gw_pass_gameweek'] == 30


def test_activate_falls_back_to_48h_when_no_window_resolvable(sub_service, offseason, monkeypatch):
    import services.subscription_service as ss
    monkeypatch.setattr(ss, '_fetch_bootstrap', lambda: offseason)

    sub_service.activate_gw_pass(42, 'polar')

    kw = sub_service.created[0]
    assert kw.get('gw_pass_gameweek') is None
    assert abs((kw['expires_at_override'] - (NOW + timedelta(hours=48))).total_seconds()) < 10


def test_future_start_pass_is_not_premium_yet(sub_service, monkeypatch):
    row = {
        'plan': 'gw_pass', 'status': 'active',
        'access_starts_at': NOW + timedelta(days=5),
        'expires_at': NOW + timedelta(days=12),
    }
    monkeypatch.setattr(sub_service, 'get_user_subscription', lambda uid: dict(row))
    assert sub_service.has_active_premium(42) is False, (
        "pass for a future GW granted premium before its window opened"
    )

    row['access_starts_at'] = NOW - timedelta(hours=1)
    assert sub_service.has_active_premium(42) is True


def test_legacy_pass_without_start_column_still_premium(sub_service, monkeypatch):
    row = {
        'plan': 'gw_pass', 'status': 'active',
        'access_starts_at': None,
        'expires_at': NOW + timedelta(hours=24),
    }
    monkeypatch.setattr(sub_service, 'get_user_subscription', lambda uid: dict(row))
    assert sub_service.has_active_premium(42) is True
