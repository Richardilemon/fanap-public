"""
Rollover watcher: alert when the FPL API starts serving a season the DB
hasn't loaded yet (the manual-detection gap in the rollover runbook).
"""
from datetime import datetime, timedelta, timezone

from scripts.rollover_watch import detect_rollover

NOW = datetime.now(timezone.utc)


def _iso(dt):
    return dt.strftime('%Y-%m-%dT%H:%M:%SZ')


def _bootstrap(gw1_deadline):
    return {'events': [
        {'id': 1, 'deadline_time': _iso(gw1_deadline), 'finished': False},
        {'id': 2, 'deadline_time': _iso(gw1_deadline + timedelta(days=7)), 'finished': False},
    ]}


def test_no_alert_during_offseason_old_api():
    # API still serving last season (GW1 deadline long past), which is loaded.
    bs = _bootstrap(NOW - timedelta(days=330))
    old_season = detect_rollover(bs, loaded_seasons={'2024-25', '2025-26'})
    assert old_season is None


def test_alert_when_new_season_published_and_not_loaded():
    gw1 = NOW + timedelta(days=45)
    result = detect_rollover(_bootstrap(gw1), loaded_seasons={'2024-25', '2025-26'})
    assert result is not None
    expected_start_year = gw1.year if gw1.month >= 7 else gw1.year - 1
    assert result['season'] == f"{expected_start_year}-{str(expected_start_year + 1)[-2:]}"
    assert result['gw1_deadline_iso'] == _iso(gw1)


def test_no_alert_once_new_season_is_loaded():
    gw1 = NOW + timedelta(days=45)
    season = f"{gw1.year}-{str(gw1.year + 1)[-2:]}" if gw1.month >= 7 else \
             f"{gw1.year - 1}-{str(gw1.year)[-2:]}"
    assert detect_rollover(_bootstrap(gw1), loaded_seasons={season}) is None


def test_no_alert_on_empty_or_malformed_bootstrap():
    assert detect_rollover({}, loaded_seasons={'2025-26'}) is None
    assert detect_rollover({'events': []}, loaded_seasons={'2025-26'}) is None
    assert detect_rollover({'events': [{'id': 1, 'deadline_time': 'garbage'}]},
                           loaded_seasons={'2025-26'}) is None
