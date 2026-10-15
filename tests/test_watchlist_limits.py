"""
Watchlist cap and "left the league" notice.

- The watchlist holds at most WATCHLIST_MAX players; every add path (button,
  add-by-name form, Scout chat) goes through add_to_watchlist() and rejects
  the 11th player instead of silently saving one My Team never shows.
- When the login sync drops saved players who are no longer in FPL (e.g. their
  club was relegated), their names are surfaced once on My Team rather than
  vanishing without explanation.
- Flash messages render on base.html pages via partials/flash_toast.html.
"""
import pytest
from flask import flash, session, render_template

import services.watchlist as wl
import routes.my_team as my_team
import routes.scout as scout
import flask_app
from flask_app import app


BOOTSTRAP = {'elements': [
    {'id': i, 'code': 1000 + i, 'web_name': f'P{i}', 'first_name': 'F', 'second_name': f'P{i}'}
    for i in range(1, 13)
]}
FULL = list(range(1, wl.WATCHLIST_MAX + 1))


@pytest.fixture
def persisted(monkeypatch):
    """Record persist calls instead of hitting FPL + the DB."""
    calls = []
    monkeypatch.setattr(wl, 'persist_watchlist', lambda: calls.append(list(session['watchlist'])))
    return calls


# --- dropped_record_names -------------------------------------------------

def test_dropped_record_names_lists_players_no_longer_in_fpl():
    _, by_code = wl.watchlist_maps(BOOTSTRAP)
    stored = [
        {'code': 1001, 'name': 'P1'},           # still in FPL
        {'code': 178186, 'name': 'Bowen'},       # relegated
        5,                                       # legacy id: no name to report
        {'code': 450070, 'name': 'Summerville'}, # relegated
    ]
    assert wl.dropped_record_names(stored, by_code) == ['Bowen', 'Summerville']


def test_dropped_record_names_handles_empty():
    assert wl.dropped_record_names(None, {}) == []
    assert wl.dropped_record_names([], {}) == []


# --- add_to_watchlist -----------------------------------------------------

def test_add_to_watchlist_adds_and_persists(persisted):
    with app.test_request_context():
        assert wl.add_to_watchlist(7) == 'added'
        assert session['watchlist'] == [7]
    assert persisted == [[7]]


def test_add_to_watchlist_existing_is_noop(persisted):
    with app.test_request_context():
        session['watchlist'] = [7]
        assert wl.add_to_watchlist(7) == 'exists'
        assert session['watchlist'] == [7]
    assert persisted == []


def test_add_to_watchlist_rejects_when_full(persisted):
    with app.test_request_context():
        session['watchlist'] = list(FULL)
        assert wl.add_to_watchlist(11) == 'full'
        assert session['watchlist'] == FULL
    assert persisted == []


# --- add paths use the cap ------------------------------------------------

@pytest.fixture
def client(monkeypatch, persisted):
    app.config['TESTING'] = True
    app.config['WTF_CSRF_ENABLED'] = False

    class _Client:
        def get_bootstrap_static(self):
            return BOOTSTRAP

    monkeypatch.setattr(my_team, 'get_fpl_client', lambda: _Client())
    with app.test_client() as c:
        yield c


def test_add_by_name_rejects_11th_player_with_message(client):
    with client.session_transaction() as s:
        s['watchlist'] = list(FULL)
    client.post('/watchlist/add-by-name', data={'player_name': 'P11'})
    with client.session_transaction() as s:
        assert s['watchlist'] == FULL
        messages = [m for _, m in s.get('_flashes', [])]
    assert any('full' in m.lower() for m in messages), messages


def test_add_by_id_route_rejects_11th_player(client):
    with client.session_transaction() as s:
        s['watchlist'] = list(FULL)
    resp = client.post('/watchlist/add/11', headers={'X-Requested-With': 'XMLHttpRequest'})
    assert resp.get_json()['status'] == 'full'
    with client.session_transaction() as s:
        assert s['watchlist'] == FULL


def test_scout_add_rejects_11th_player(monkeypatch, persisted):
    monkeypatch.setattr(scout, 'extract_player_name_from_message', lambda m: 'P11')
    monkeypatch.setattr(scout, 'find_player_by_name',
                        lambda n: {'id': 11, 'name': 'P11', 'team': 'ARS', 'price': 5.0, 'form': '1.0'})
    with app.test_request_context():
        session['watchlist'] = list(FULL)
        reply = scout.handle_watchlist_command('watchlist_add', 'add P11 to watchlist')
        assert session['watchlist'] == FULL
    assert 'full' in reply.lower()
    assert persisted == []


# --- dropped-player notice ------------------------------------------------

def test_sync_records_dropped_names_for_my_team(monkeypatch):
    saved = []

    class _Dna:
        def get_watchlist(self, user_id):
            return [{'code': 1001, 'name': 'P1'}, {'code': 178186, 'name': 'Bowen'}]

        def save_watchlist(self, user_id, records):
            saved.append(records)

    class _Client:
        def get_bootstrap_static(self):
            return BOOTSTRAP

    monkeypatch.setattr(wl, '_get_fpl_client', lambda: _Client())
    monkeypatch.setattr('services.manager_dna.get_dna_service', lambda: _Dna())
    with app.test_request_context():
        session['user_id'] = 13
        wl.sync_watchlist_from_db()
        assert session['watchlist'] == [1]
        assert wl.pop_dropped_notice() == ['Bowen']
        assert wl.pop_dropped_notice() == []  # shown once
    assert saved == [[{'code': 1001, 'name': 'P1'}]]


def test_sync_without_drops_sets_no_notice(monkeypatch):
    class _Dna:
        def get_watchlist(self, user_id):
            return [{'code': 1001, 'name': 'P1'}]

        def save_watchlist(self, user_id, records):
            pass

    class _Client:
        def get_bootstrap_static(self):
            return BOOTSTRAP

    monkeypatch.setattr(wl, '_get_fpl_client', lambda: _Client())
    monkeypatch.setattr('services.manager_dna.get_dna_service', lambda: _Dna())
    with app.test_request_context():
        session['user_id'] = 13
        wl.sync_watchlist_from_db()
        assert wl.pop_dropped_notice() == []


# --- flash toast ----------------------------------------------------------

def test_flash_toast_renders_flashed_messages(monkeypatch):
    monkeypatch.setattr(flask_app, '_get_cached_gw_context', lambda: {})
    with app.test_request_context():
        flash('Watchlist full', 'error')
        html = render_template('partials/flash_toast.html')
    assert 'Watchlist full' in html


def test_base_includes_flash_toast_in_overridable_block():
    src = app.jinja_env.loader.get_source(app.jinja_env, 'base.html')[0]
    assert "{% block flashes %}" in src
    assert "partials/flash_toast.html" in src


@pytest.mark.parametrize('template', ['rival.html', 'connect_team.html', 'admin_login.html'])
def test_pages_with_inline_flashes_suppress_toast(template):
    """These render flashes inline; the toast would show them twice."""
    src = app.jinja_env.loader.get_source(app.jinja_env, template)[0]
    assert "{% block flashes %}{% endblock %}" in src


def test_dropped_notice_partial_names_players(monkeypatch):
    monkeypatch.setattr(flask_app, '_get_cached_gw_context', lambda: {})
    with app.test_request_context():
        html = render_template('partials/watchlist_dropped_notice.html',
                               watchlist_dropped=['Bowen', 'Summerville'])
    assert 'Bowen and Summerville' in html
    assert 'left the Premier League' in html


def test_dropped_notice_partial_empty_renders_nothing(monkeypatch):
    monkeypatch.setattr(flask_app, '_get_cached_gw_context', lambda: {})
    with app.test_request_context():
        html = render_template('partials/watchlist_dropped_notice.html', watchlist_dropped=[])
    assert html.strip() == ''


def test_my_team_template_includes_dropped_notice():
    src = app.jinja_env.loader.get_source(app.jinja_env, 'my_team.html')[0]
    assert 'partials/watchlist_dropped_notice.html' in src
