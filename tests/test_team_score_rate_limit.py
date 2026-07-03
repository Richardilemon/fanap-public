"""
F-12: the by-id team-score endpoint is compute-heavy and enumerable —
verify the rate limiter is wired in (429 + Retry-After when denied).
"""
import pytest

from flask_app import app


@pytest.fixture
def client():
    app.config['TESTING'] = True
    with app.test_client() as c:
        yield c


def test_team_score_by_id_returns_429_when_rate_limited(client, monkeypatch):
    monkeypatch.setattr('services.rate_limit.enforce', lambda *a, **k: (False, 42))
    resp = client.get('/api/team-score/12345')
    assert resp.status_code == 429
    assert resp.headers.get('Retry-After') == '42'
