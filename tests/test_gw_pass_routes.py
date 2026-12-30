"""
GW pass purchase plumbing: off-season block, gw metadata through Polar
checkout, and webhook → activation passthrough.
"""
from datetime import datetime, timedelta, timezone

import pytest

import routes.subscription as sub_routes
from flask_app import app

NOW = datetime.now(timezone.utc)


def _iso(dt):
    return dt.strftime('%Y-%m-%dT%H:%M:%SZ')


IN_SEASON = {'events': [
    {'id': 30, 'deadline_time': _iso(NOW + timedelta(days=3)),
     'finished': False, 'is_current': False, 'is_next': True},
    {'id': 31, 'deadline_time': _iso(NOW + timedelta(days=10)),
     'finished': False, 'is_current': False, 'is_next': False},
    {'id': 32, 'deadline_time': _iso(NOW + timedelta(days=17)),
     'finished': False, 'is_current': False, 'is_next': False},
]}

OFFSEASON = {'events': [
    {'id': 38, 'deadline_time': _iso(NOW - timedelta(days=40)),
     'finished': True, 'is_current': False, 'is_next': False},
]}


class _FakePolar:
    is_configured = True

    def __init__(self):
        self.checkout_kwargs = None

    def get_product_id(self, plan, billing):
        return 'prod_gw_pass'

    def create_checkout(self, **kwargs):
        self.checkout_kwargs = kwargs
        return 'https://polar.example/checkout'


@pytest.fixture
def client():
    app.config['TESTING'] = True
    app.config['WTF_CSRF_ENABLED'] = False
    with app.test_client() as c:
        yield c


def test_gw_pass_purchase_blocked_offseason(client, monkeypatch):
    monkeypatch.setattr(sub_routes, '_fetch_bootstrap', lambda: OFFSEASON, raising=False)
    monkeypatch.setattr(sub_routes, 'get_polar_service', lambda: _FakePolar())
    resp = client.post('/subscribe/polar', json={
        'email': 'a@b.com', 'plan': 'gw_pass', 'billing_cycle': 'once',
    })
    assert resp.status_code == 400
    assert 'season' in resp.get_json()['error'].lower()


def test_gw_pass_checkout_embeds_resolved_gw(client, monkeypatch):
    fake = _FakePolar()
    monkeypatch.setattr(sub_routes, '_fetch_bootstrap', lambda: IN_SEASON, raising=False)
    monkeypatch.setattr(sub_routes, 'get_polar_service', lambda: fake)
    resp = client.post('/subscribe/polar', json={
        'email': 'a@b.com', 'plan': 'gw_pass', 'billing_cycle': 'once', 'gw': 32,
    })
    assert resp.status_code == 200
    assert fake.checkout_kwargs['custom_data']['gw'] == '32'


def test_gw_pass_checkout_defaults_invalid_gw_to_next(client, monkeypatch):
    fake = _FakePolar()
    monkeypatch.setattr(sub_routes, '_fetch_bootstrap', lambda: IN_SEASON, raising=False)
    monkeypatch.setattr(sub_routes, 'get_polar_service', lambda: fake)
    resp = client.post('/subscribe/polar', json={
        'email': 'a@b.com', 'plan': 'gw_pass', 'billing_cycle': 'once', 'gw': 7,
    })
    assert resp.status_code == 200
    assert fake.checkout_kwargs['custom_data']['gw'] == '30'


def test_premium_plan_checkout_unaffected(client, monkeypatch):
    fake = _FakePolar()
    monkeypatch.setattr(sub_routes, '_fetch_bootstrap', lambda: OFFSEASON, raising=False)
    monkeypatch.setattr(sub_routes, 'get_polar_service', lambda: fake)
    resp = client.post('/subscribe/polar', json={
        'email': 'a@b.com', 'plan': 'premium_regular', 'billing_cycle': 'monthly',
    })
    # Off-season must not block ordinary subscriptions
    assert resp.status_code == 200
    assert 'gw' not in fake.checkout_kwargs['custom_data']


_GW_CONTEXT = {
    'current_gameweek': 29, 'gw_finished': True, 'next_gameweek': 30,
    'deadline_countdown': None, 'deadline_iso': None,
    'is_offseason': False, 'season': '2025-26',
}


def _stub_globals(monkeypatch):
    """Template renders run inject_globals, which hits the DB for the shared
    GW context — stub it so render tests stay hermetic."""
    import flask_app
    monkeypatch.setattr(flask_app, '_get_cached_gw_context', lambda: dict(_GW_CONTEXT))


def test_pricing_page_renders_picker_in_season(client, monkeypatch):
    _stub_globals(monkeypatch)
    # The picker only renders when a payment provider is configured; don't
    # depend on the developer's local .env for that.
    import types
    monkeypatch.setattr(sub_routes, 'get_polar_service',
                        lambda: types.SimpleNamespace(is_configured=True))
    monkeypatch.setattr(sub_routes, '_fetch_bootstrap', lambda: IN_SEASON, raising=False)
    resp = client.get('/pricing')
    body = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert '<select id="gw-pass-gw"' in body   # the picker select
    assert 'GW 30' in body                     # default option label
    assert '48-hour' not in body               # old copy fully gone


def test_pricing_page_renders_disabled_state_offseason(client, monkeypatch):
    _stub_globals(monkeypatch)
    monkeypatch.setattr(sub_routes, '_fetch_bootstrap', lambda: OFFSEASON, raising=False)
    resp = client.get('/pricing')
    body = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert '<select id="gw-pass-gw"' not in body
    assert 'fixtures are published' in body    # off-season explanation copy


def test_polar_order_webhook_passes_gw_to_activation(monkeypatch):
    calls = {}

    class _FakeSubSvc:
        def get_payment_by_reference(self, ref):
            return None

        def activate_gw_pass(self, user_id, provider, gameweek=None):
            calls['gameweek'] = gameweek
            return 1

        def record_payment(self, **kwargs):
            calls['payment'] = True

    monkeypatch.setattr(sub_routes, 'get_subscription_service', lambda: _FakeSubSvc())
    monkeypatch.setattr(sub_routes, '_resolve_user', lambda email, md: 42)

    polar = _FakePolar()
    order = {
        'id': 'order_1',
        'product_id': 'prod_gw_pass',
        'metadata': {'plan': 'gw_pass', 'gw': '31'},
        'customer': {'email': 'a@b.com'},
        'amount': 100,
        'currency': 'USD',
    }
    sub_routes._handle_polar_order_created(order, polar)
    assert calls['gameweek'] == 31
    assert calls.get('payment')
