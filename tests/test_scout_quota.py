"""
F-14: anonymous Scout quota must survive a cookie clear.

The daily free quota was keyed only to the session-cookie UUID — clearing
cookies minted a fresh fingerprint and reset the allowance. Quota now binds
to an IP+User-Agent bucket as well (anonymous users) and to user_id
(logged-in users); the effective usage is the busiest bucket.
"""
import pytest

from services.subscription_service import SubscriptionService, FREE_SCOUT_DAILY_LIMIT


@pytest.fixture
def svc(monkeypatch):
    service = SubscriptionService.__new__(SubscriptionService)
    service.database_url = 'postgresql://test'
    # No premium short-circuit in these tests
    monkeypatch.setattr(service, 'has_active_premium', lambda uid: False, raising=False)

    service.counts = {}   # bucket key -> count
    service.writes = []   # captured insert params

    def fake_query(query, params=None):
        if 'user_id = %s' in query:
            return [{'cnt': service.counts.get(('user', params[0]), 0)}]
        return [{'cnt': service.counts.get(('session', params[0]), 0)}]

    def fake_write(query, params=None):
        service.writes.append(params)

    monkeypatch.setattr(service, 'execute_query', fake_query, raising=False)
    monkeypatch.setattr(service, 'execute_write', fake_write, raising=False)
    return service


def test_cookie_clear_does_not_reset_anonymous_quota(svc):
    # The IP+UA bucket is exhausted; the (freshly minted) session bucket is empty.
    svc.counts[('session', 'ipua:abc123')] = FREE_SCOUT_DAILY_LIMIT
    usage = svc.check_scout_usage('fresh-session-uuid', user_id=None, alt_id='ipua:abc123')
    assert usage['remaining'] == 0, (
        "clearing cookies granted a fresh quota — IP+UA bucket ignored"
    )


def test_anonymous_usage_records_both_buckets(svc):
    svc.record_scout_usage('session-uuid', user_id=None, alt_id='ipua:abc123')
    recorded_keys = [p[0] for p in svc.writes]
    assert 'session-uuid' in recorded_keys
    assert 'ipua:abc123' in recorded_keys


def test_logged_in_quota_binds_to_user_id(svc):
    svc.counts[('user', 42)] = FREE_SCOUT_DAILY_LIMIT
    usage = svc.check_scout_usage('fresh-session-uuid', user_id=42, alt_id='ipua:other')
    assert usage['remaining'] == 0, (
        "logged-in user reset quota by clearing cookies — user_id bucket ignored"
    )


def test_fresh_user_gets_full_quota(svc):
    usage = svc.check_scout_usage('new-session', user_id=None, alt_id='ipua:new')
    assert usage['remaining'] == FREE_SCOUT_DAILY_LIMIT
