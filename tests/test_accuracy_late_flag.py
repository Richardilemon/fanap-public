"""
Predictions captured at/after the GW deadline are flagged on the public
accuracy page. 2026-27 GW2's snapshot was taken 2026-08-28 20:47 UTC — after
the 17:30 deadline and 1h47m after the first kickoff — so it must not read as
an ordinary pre-deadline prediction.
"""
from datetime import datetime, timezone

from services.prediction_feedback import get_prediction_feedback_service

DEADLINES = {
    2: datetime(2026, 8, 28, 17, 30, tzinfo=timezone.utc),
    3: datetime(2026, 9, 4, 17, 30, tzinfo=timezone.utc),
}


def _fake_query(sql, params=None):
    if 'FROM prediction_snapshots' in sql:
        # created_at is `timestamp without time zone`, stored in UTC.
        return [
            {'gameweek': 2, 'captured_at': datetime(2026, 8, 28, 20, 47)},
            {'gameweek': 3, 'captured_at': datetime(2026, 9, 4, 13, 21)},
        ]
    if 'GROUP BY gameweek' in sql and 'COUNT(DISTINCT' not in sql:
        return [{'gameweek': 2, 'sample_size': 296}, {'gameweek': 3, 'sample_size': 357}]
    return [{}]


def test_late_capture_is_flagged(monkeypatch):
    svc = get_prediction_feedback_service()
    monkeypatch.setattr(svc, 'execute_query', _fake_query)
    rows = {r['gameweek']: r for r in svc.get_accuracy_by_gameweek('2026-27', deadlines=DEADLINES)['rows']}
    assert rows[2]['captured_late'] is True
    assert rows[3]['captured_late'] is False
    assert rows[2]['captured_at'] == datetime(2026, 8, 28, 20, 47, tzinfo=timezone.utc)


def test_capture_exactly_at_deadline_is_late(monkeypatch):
    svc = get_prediction_feedback_service()

    def q(sql, params=None):
        if 'FROM prediction_snapshots' in sql:
            return [{'gameweek': 3, 'captured_at': datetime(2026, 9, 4, 17, 30)}]
        return _fake_query(sql, params)

    monkeypatch.setattr(svc, 'execute_query', q)
    rows = {r['gameweek']: r for r in svc.get_accuracy_by_gameweek('2026-27', deadlines=DEADLINES)['rows']}
    assert rows[3]['captured_late'] is True


def test_no_deadlines_means_no_flags(monkeypatch):
    """Past seasons: deadlines aren't available, so nothing is flagged (or queried)."""
    svc = get_prediction_feedback_service()
    seen = []

    def q(sql, params=None):
        seen.append(sql)
        return _fake_query(sql, params)

    monkeypatch.setattr(svc, 'execute_query', q)
    rows = svc.get_accuracy_by_gameweek('2025-26')['rows']
    assert all(r['captured_late'] is False for r in rows)
    assert not any('FROM prediction_snapshots' in s for s in seen)


def test_accuracy_template_shows_late_badge():
    from flask_app import app
    src = app.jinja_env.loader.get_source(app.jinja_env, 'prediction_accuracy.html')[0]
    assert 'captured_late' in src and 'captured late' in src.lower()


def test_accuracy_route_passes_current_season_deadlines(monkeypatch):
    import routes.analysis as analysis
    import services.prediction_feedback as pf
    from flask_app import app
    import flask_app

    captured = {}

    class _Svc:
        def get_accuracy_by_gameweek(self, season, min_sample=30, deadlines=None):
            captured['deadlines'] = deadlines
            return {'rows': [], 'summary': {}, 'min_sample': 30}

        def get_captain_call_scorecard(self, season):
            return None

    class _Client:
        def get_bootstrap_static(self):
            return {'events': [{'id': 2, 'deadline_time': '2026-08-28T17:30:00Z'}]}

    monkeypatch.setattr(pf, 'get_prediction_feedback_service', lambda: _Svc())
    monkeypatch.setattr(analysis, '_bootstrap_client', lambda: _Client())
    monkeypatch.setattr(flask_app, '_get_cached_gw_context', lambda: {})
    app.config['TESTING'] = True
    with app.test_client() as c:
        assert c.get('/analysis/accuracy').status_code == 200
    assert captured['deadlines'] == {2: datetime(2026, 8, 28, 17, 30, tzinfo=timezone.utc)}
