"""
Tests for the SERP press-conference source (_fetch_press_serp). Network-free:
requests.get is monkeypatched. Asserts snippet extraction, graceful skip with no
key, and per-team error isolation.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import services.press_conferences as pc


class _Resp:
    def __init__(self, payload, raise_exc=None):
        self._payload = payload
        self._raise = raise_exc

    def raise_for_status(self):
        if self._raise:
            raise self._raise

    def json(self):
        return self._payload


def _service():
    # Bypass __init__ (which wants DB/Anthropic) — we only test _fetch_press_serp.
    return pc.PressConferenceService.__new__(pc.PressConferenceService)


def test_extracts_team_prefixed_snippets(monkeypatch):
    monkeypatch.setenv('SERP_API_KEY', 'k')
    payload = {'organic_results': [
        {'title': 'Arteta on Saka', 'snippet': "Saka is a doubt, we'll assess him."},
        {'title': 'No snippet here'},  # skipped (no snippet)
    ]}
    monkeypatch.setattr(pc.requests, 'get', lambda *a, **k: _Resp(payload))
    texts = _service()._fetch_press_serp(['Arsenal'])
    assert texts == ["[Arsenal] Arteta on Saka: Saka is a doubt, we'll assess him."]


def test_no_key_returns_empty(monkeypatch):
    monkeypatch.delenv('SERP_API_KEY', raising=False)
    called = {'n': 0}
    monkeypatch.setattr(pc.requests, 'get', lambda *a, **k: called.__setitem__('n', called['n'] + 1))
    assert _service()._fetch_press_serp(['Arsenal', 'Chelsea']) == []
    assert called['n'] == 0   # never hits the network without a key


def test_per_team_error_isolated(monkeypatch):
    monkeypatch.setenv('SERP_API_KEY', 'k')
    ok = {'organic_results': [{'title': 'T', 'snippet': 'fit and available'}]}

    def fake_get(url, params=None, timeout=None):
        if params['q'].startswith('Arsenal'):
            return _Resp({}, raise_exc=RuntimeError('429'))   # Arsenal fails
        return _Resp(ok)

    monkeypatch.setattr(pc.requests, 'get', fake_get)
    texts = _service()._fetch_press_serp(['Arsenal', 'Chelsea'])
    assert texts == ['[Chelsea] T: fit and available']        # Chelsea still returned
