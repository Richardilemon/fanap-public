# tests/test_report_card_routes.py
import html

import pytest

import flask_app
import routes.report_card as rc
from flask_app import app
from tests.test_share_cards import REPORT

BOOT = {'events': [{'id': g, 'finished': True, 'data_checked': True,
                    'deadline_time': '2026-09-01T10:00:00Z'} for g in range(1, 10)],
        'elements': []}
CARDS = {g: dict(REPORT, gameweek=g) for g in range(2, 10)}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv('REPORT_CARD_ENABLED', '1')
    monkeypatch.setattr(rc, '_bootstrap', lambda: BOOT)
    monkeypatch.setattr(rc, 'cached_cards', lambda team_id, season: {})
    monkeypatch.setattr(rc, 'get_season_cards', lambda *a, **k: CARDS)
    monkeypatch.setattr(rc, 'gameweeks_with_predictions', lambda season, gws: set(gws))
    monkeypatch.setattr('services.rate_limit.enforce', lambda *a, **k: (True, 0))
    monkeypatch.setattr(flask_app, '_get_cached_gw_context', lambda: {})
    app.config['TESTING'] = True
    with app.test_client() as c:
        yield c


def test_flag_off_404(client, monkeypatch):
    monkeypatch.delenv('REPORT_CARD_ENABLED')
    assert client.get('/report-card').status_code == 404
    assert client.get('/report-card/123').status_code == 404
    assert client.get('/share/report-card/123/9.png').status_code == 404


def test_lookup_form_and_redirect(client):
    assert b'Team ID' in client.get('/report-card').data
    resp = client.get('/report-card?team_id=123')
    assert resp.status_code == 302 and resp.headers['Location'].endswith('/report-card/123')


def test_page_defaults_to_latest_gw_with_og_tags(client):
    html = client.get('/report-card/123').get_data(as_text=True)
    assert 'GW9' in html and 'Unlucky' in html and 'You 0–1 fanap' in html and 'Lucky FC' in html
    assert 'Decisions' not in html
    assert '/share/report-card/123/9.png' in html and 'og:image' in html


@pytest.mark.parametrize('gw', ['1', '40', 'abc'])
def test_out_of_range_gw_falls_back_to_latest(client, gw):
    assert 'GW9 report card' in client.get(f'/report-card/123?gw={gw}').get_data(as_text=True)


def test_unknown_team_404(client, monkeypatch):
    def boom(*a, **k):
        raise rc.TeamNotFound(1)
    monkeypatch.setattr(rc, 'get_season_cards', boom)
    resp = client.get('/report-card/999999999')
    assert resp.status_code == 404 and "couldn't find" in html.unescape(resp.get_data(as_text=True)).lower()


def test_non_numeric_team_id_404(client):
    assert client.get('/report-card/abc').status_code == 404


def test_fpl_down_503(client, monkeypatch):
    def boom(*a, **k):
        raise rc.FPLUnavailable('x')
    monkeypatch.setattr(rc, 'get_season_cards', boom)
    resp = client.get('/report-card/123')
    assert resp.status_code == 503 and "Couldn't reach FPL" in html.unescape(resp.get_data(as_text=True))


def test_uncached_lookup_rate_limited(client, monkeypatch):
    monkeypatch.setattr('services.rate_limit.enforce', lambda *a, **k: (False, 42))
    resp = client.get('/report-card/123')
    assert resp.status_code == 429 and resp.headers['Retry-After'] == '42'


def test_global_fpl_cap_503_with_retry_after(client, monkeypatch):
    def enforce(bucket, key, limits):
        return (True, 0) if bucket == 'report_card_lookup' else (False, 17)
    monkeypatch.setattr('services.rate_limit.enforce', enforce)
    resp = client.get('/report-card/123')
    assert resp.status_code == 503 and resp.headers['Retry-After'] == '17'
    assert "Couldn't reach FPL" in html.unescape(resp.get_data(as_text=True))


def test_cached_lookup_not_rate_limited(client, monkeypatch):
    monkeypatch.setattr(rc, 'cached_cards', lambda team_id, season: CARDS)
    monkeypatch.setattr('services.rate_limit.enforce', lambda *a, **k: (False, 42))
    assert client.get('/report-card/123').status_code == 200


def test_cached_plus_no_prediction_gws_not_rate_limited(client, monkeypatch):
    monkeypatch.setattr(rc, 'cached_cards',
                        lambda team_id, season: {g: CARDS[g] for g in range(2, 8)})
    monkeypatch.setattr(rc, 'gameweeks_with_predictions', lambda season, gws: set())
    monkeypatch.setattr('services.rate_limit.enforce', lambda *a, **k: (False, 42))
    assert client.get('/report-card/123').status_code == 200


UNGRADED = dict(REPORT, gameweek=9, summary=None,
                result=dict(REPORT['result'], captain=None, transfers=[], decisions_xp=0.0,
                            luck_pts=0.0))


def test_ungradable_gw_shows_message_without_summary_or_share(client, monkeypatch):
    monkeypatch.setattr(rc, 'get_season_cards', lambda *a, **k: {**CARDS, 9: UNGRADED})
    body = client.get('/report-card/123').get_data(as_text=True)
    assert 'Not enough to grade this gameweek' in body
    assert 'property="og:image"' not in body and '>Share card</a>' not in body


def test_season_strip_bar_height_clamped(client, monkeypatch):
    big = dict(REPORT, gameweek=9, result=dict(REPORT['result'], luck_pts=40.0))
    monkeypatch.setattr(rc, 'get_season_cards', lambda *a, **k: {**CARDS, 9: big})
    body = client.get('/report-card/123').get_data(as_text=True)
    assert 'height: 96px' in body and 'height: 160px' not in body


def test_png_404_when_no_summary(client, monkeypatch):
    monkeypatch.setattr(rc, 'render_png', lambda svg: b'PNG')
    monkeypatch.setattr(rc, 'cached_cards', lambda team_id, season: {9: UNGRADED})
    assert client.get('/share/report-card/123/9.png').status_code == 404


def test_png_from_cache_only(client, monkeypatch):
    monkeypatch.setattr(rc, 'render_png', lambda svg: b'PNG')
    assert client.get('/share/report-card/123/9.png').status_code == 404   # not cached
    monkeypatch.setattr(rc, 'cached_cards', lambda team_id, season: CARDS)
    resp = client.get('/share/report-card/123/9.png')
    assert resp.status_code == 200 and resp.mimetype == 'image/png'


def test_out_of_range_team_id_404(client, monkeypatch):
    def boom(*a, **k):
        raise AssertionError('DB reached')
    monkeypatch.setattr(rc, 'cached_cards', boom)
    assert client.get('/report-card/2147483648').status_code == 404
    assert client.get('/share/report-card/99999999999/9.png').status_code == 404


def test_non_ascii_digit_team_id_400(client):
    assert client.get('/report-card?team_id=\u00b2').status_code == 400


def test_landing_links_report_card_only_when_enabled(client, monkeypatch):
    assert b'/report-card' in client.get('/').data
    monkeypatch.delenv('REPORT_CARD_ENABLED')
    assert b'/report-card' not in client.get('/').data


def test_gw_recap_links_report_card_only_when_enabled(client, monkeypatch):
    import routes.recap as recap
    monkeypatch.setattr(recap, '_available_postgw_gws', lambda season: [5])
    monkeypatch.setattr(recap, 'execute', lambda *a, **k: [])
    body = client.get('/gw-recap').data
    assert b'/report-card' in body
    assert b'Were your GW5 calls good' in body
    monkeypatch.delenv('REPORT_CARD_ENABLED')
    assert b'/report-card' not in client.get('/gw-recap').data


def test_gw_recap_link_without_gameweek(client, monkeypatch):
    import routes.recap as recap
    monkeypatch.setattr(recap, '_available_postgw_gws', lambda season: [])
    body = client.get('/gw-recap').data
    assert b'/report-card' in body
    assert b'Were your calls good' in body
    assert b'Were your GWNone' not in body  # page header itself renders GWNone (pre-existing)
