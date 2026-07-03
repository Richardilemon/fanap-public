"""
F-15: page-view tracking must not block the request cycle.

log_page_view previously did a synchronous psycopg2.connect + INSERT (and a
blocking geo HTTP call on cache miss) inside after_request — a request flood
saturated the DB with connection churn. It now enqueues onto a bounded buffer
drained by a background flusher; under flood the buffer drops oldest events
instead of stacking DB work.
"""
import pytest

from services.analytics_tracker import AnalyticsTracker


@pytest.fixture
def tracker(monkeypatch):
    t = AnalyticsTracker()  # conftest provides DATABASE_URL
    t.writes = []

    def fake_write_batch(events):
        t.writes.extend(events)

    monkeypatch.setattr(t, '_write_events', fake_write_batch, raising=False)
    # Geo lookup must never fire in the request path
    monkeypatch.setattr(
        t, 'lookup_country',
        lambda ip, ip_hash: (_ for _ in ()).throw(AssertionError("geo lookup ran synchronously")),
    )
    return t


def _view(tracker, path='/x'):
    tracker.log_page_view(session_id='s1', path=path, ip='203.0.113.5')


def test_log_page_view_does_not_write_synchronously(tracker):
    _view(tracker)
    assert tracker.writes == [], "log_page_view hit the DB in the request path"


def test_flush_writes_enqueued_events(tracker, monkeypatch):
    # Geo allowed at flush time (off the request path) — return a canned code.
    monkeypatch.setattr(tracker, 'lookup_country', lambda ip, ip_hash: 'GB')
    _view(tracker, '/a')
    _view(tracker, '/b')
    tracker.flush()
    assert len(tracker.writes) == 2
    paths = [e['path'] for e in tracker.writes]
    assert paths == ['/a', '/b']
    assert tracker.writes[0]['country_code'] == 'GB'


def test_buffer_is_bounded_under_flood(tracker, monkeypatch):
    monkeypatch.setattr(tracker, 'lookup_country', lambda ip, ip_hash: None)
    for i in range(2000):
        _view(tracker, f'/flood/{i}')
    tracker.flush()
    assert len(tracker.writes) <= 500, "unbounded buffer — flood memory risk"
    # The newest events survive, the oldest are dropped
    assert tracker.writes[-1]['path'] == '/flood/1999'
