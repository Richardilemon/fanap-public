"""Polar API version pinning.

Polar picks the API version from the `Polar-Version` header. Without it,
requests silently follow Polar's default, which moves to 2027-01 (breaking
changes) on 2027-01-11. Every request must pin an explicit version.
"""
import services.polar_service as ps


def _configured(monkeypatch):
    for name in (
        'POLAR_ACCESS_TOKEN', 'POLAR_ORGANIZATION_ID', 'POLAR_WEBHOOK_SECRET',
        'POLAR_PRODUCT_PREMIUM_MONTHLY', 'POLAR_PRODUCT_PREMIUM_YEARLY',
        'POLAR_PRODUCT_GW_PASS',
    ):
        monkeypatch.setenv(name, f'test-{name.lower()}')
    return ps.PolarService()


def test_headers_pin_polar_api_version(monkeypatch):
    svc = _configured(monkeypatch)
    assert svc._headers()['Polar-Version'] == '2026-10'


def test_create_checkout_sends_pinned_version(monkeypatch):
    svc = _configured(monkeypatch)
    captured = {}

    class _Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {'url': 'https://polar.example/checkout'}

    def fake_post(url, json=None, headers=None, timeout=None):
        captured['headers'] = headers
        return _Resp()

    monkeypatch.setattr(ps.requests, 'post', fake_post)

    url = svc.create_checkout('a@example.com', 'prod_123')

    assert url == 'https://polar.example/checkout'
    assert captured['headers']['Polar-Version'] == ps.POLAR_API_VERSION
