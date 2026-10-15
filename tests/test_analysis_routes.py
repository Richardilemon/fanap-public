"""Regression: the /analysis/ index must redirect to discovery, not 500.

The index route rendered analysis1.html directly without the `summary` context
that only the discovery view builds, raising UndefinedError('summary') — a 500
present since the app's first commit. It should redirect to /analysis/discovery.
"""
import pytest

from flask_app import app


@pytest.fixture
def client():
    app.config['TESTING'] = True
    with app.test_client() as c:
        yield c


def test_analysis_index_redirects_to_discovery(client):
    resp = client.get('/analysis/', follow_redirects=False)
    assert resp.status_code in (301, 302)
    assert '/analysis/discovery' in resp.headers.get('Location', '')
