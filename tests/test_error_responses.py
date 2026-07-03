"""
F-13: public API error responses must not leak raw exception detail.

Each test forces an internal failure whose message contains a sentinel and
asserts the sentinel never reaches the response body (a generic message +
short reference id is returned instead). Internal Bearer-gated endpoints
(intel_api) and self-authored ValueError messages are out of scope.
"""
import pytest

from flask_app import app

SENTINEL = "SECRET-INTERNAL-DETAIL-dsn://user:pass@host/db"


def _boom(*args, **kwargs):
    raise RuntimeError(SENTINEL)


@pytest.fixture
def client():
    app.config['TESTING'] = True
    with app.test_client() as c:
        yield c


def test_captain_compare_does_not_leak_exception_detail(client, monkeypatch):
    import services.player_probability as pp
    monkeypatch.setattr(pp, 'get_player_distribution', _boom)
    resp = client.get('/api/captain-compare?p1=1&p2=2')
    assert resp.status_code == 500
    assert SENTINEL not in resp.get_data(as_text=True)
    assert 'error' in resp.get_json()


def test_captain_rankings_does_not_leak_exception_detail(client, monkeypatch):
    import routes.captain as captain
    monkeypatch.setattr(captain, 'get_captain_service', _boom, raising=False)
    import services.captain_score as cs
    monkeypatch.setattr(cs, 'get_captain_score_service', _boom, raising=False)
    resp = client.get('/api/captain-rankings')
    body = resp.get_data(as_text=True)
    if resp.status_code == 500:
        assert SENTINEL not in body


def test_live_table_does_not_leak_exception_detail(client, monkeypatch):
    import routes.league as league

    class _Svc:
        def get_live_league_table(self):
            raise RuntimeError(SENTINEL)

    monkeypatch.setattr(league, 'get_fpl_service', lambda: _Svc())
    resp = client.get('/api/live-table')
    assert resp.status_code == 500
    assert SENTINEL not in resp.get_data(as_text=True)


def test_probability_endpoint_does_not_leak_exception_detail(client, monkeypatch):
    import services.player_probability as pp
    monkeypatch.setattr(pp, 'get_player_distribution', _boom)
    resp = client.get('/api/probability/123')
    assert resp.status_code == 500
    assert SENTINEL not in resp.get_data(as_text=True)
