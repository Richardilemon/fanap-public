"""
Automated pre/post-GW tracking (intel/gw_tracking.py).

Fanap's public captain-call scorecard grades the pre-deadline picks stored in a
pre-GW snapshot. Those snapshots used to be local JSON files captured by hand,
so none existed for 2026-27 GW1-7. They now live in the DB (gw_pregw_snapshot)
and are captured by a scheduled job — and NEVER after the deadline, so the
public record can't contain hindsight picks.
"""
from datetime import datetime, timedelta, timezone

import pytest

import intel.gw_tracking as t
import intel.pipeline as pipeline

DL = datetime(2026, 10, 23, 17, 30, tzinfo=timezone.utc)


# --- when to capture the pre-GW snapshot ----------------------------------

def test_capture_inside_window():
    assert t.should_capture_pre(DL - timedelta(hours=5), DL) == (True, 'capture')


def test_capture_window_is_48h():
    """GitHub drops most 3-hourly runs (2-4 of 8 ran per day in Nov 2026), so
    a 24h window gave only ~2-3 attempts. 48h gives ~5+ even at that rate;
    each later run refreshes the capture, so the newest one still wins."""
    assert t.should_capture_pre(DL - timedelta(hours=47), DL) == (True, 'capture')
    assert t.should_capture_pre(DL - timedelta(hours=49), DL) == (False, 'too_early')


def test_existing_capture_is_refreshed_before_deadline():
    """Latest pre-deadline capture wins (picks up late team news)."""
    assert t.should_capture_pre(DL - timedelta(minutes=30), DL) == (True, 'capture')


@pytest.mark.parametrize('now', [DL, DL + timedelta(minutes=1)])
def test_never_capture_at_or_after_deadline(now):
    assert t.should_capture_pre(now, DL) == (False, 'deadline_passed')


# --- alarm when a capture is still missing close to the deadline ----------

def test_alarm_when_missing_within_6h():
    assert t.should_alarm(DL - timedelta(hours=5), DL, captured=False) is True


def test_no_alarm_when_captured_or_early_or_past():
    assert t.should_alarm(DL - timedelta(hours=5), DL, captured=True) is False
    assert t.should_alarm(DL - timedelta(hours=7), DL, captured=False) is False
    assert t.should_alarm(DL + timedelta(minutes=1), DL, captured=False) is False


# --- target GW: the NEXT one, never the GW being played --------------------

def test_target_is_next_gw_even_while_current_is_live():
    """The old prediction job took the first *unfinished* GW, i.e. the live
    one after its deadline — how 2026-27 GW2 got captured mid-match."""
    events = [
        {'id': 2, 'is_current': True, 'finished': False, 'deadline_time': '2026-08-28T17:30:00Z'},
        {'id': 3, 'is_next': True, 'finished': False, 'deadline_time': '2026-09-04T17:30:00Z'},
    ]
    gw, deadline = t.next_deadline(events)
    assert gw == 3 and deadline == datetime(2026, 9, 4, 17, 30, tzinfo=timezone.utc)


def test_no_next_gw_at_season_end():
    assert t.next_deadline([{'id': 38, 'is_current': True, 'finished': True}]) == (None, None)


# --- prediction snapshot uses the same guard -------------------------------

def test_prediction_capture_refused_after_deadline(monkeypatch):
    calls = []
    monkeypatch.setattr(t, '_prediction_service', lambda: type('S', (), {
        'capture_predictions_snapshot': lambda self, gw, season: calls.append(gw) or 400})())
    with pytest.raises(t.SnapshotAfterDeadline):
        t.capture_predictions(3, '2026-27', DL, now=DL + timedelta(seconds=1))
    assert calls == []
    assert t.capture_predictions(3, '2026-27', DL, now=DL - timedelta(hours=1)) == 400
    assert calls == [3]


def test_guard_rejects_snapshot_taken_after_deadline():
    with pytest.raises(t.SnapshotAfterDeadline):
        t.assert_before_deadline(DL + timedelta(seconds=1), DL)
    t.assert_before_deadline(DL - timedelta(seconds=1), DL)  # fine


def test_parse_deadline_handles_fpl_format():
    assert t.parse_deadline('2026-10-23T17:30:00Z') == DL


# --- which GWs get a recap ------------------------------------------------

EVENTS = [
    {'id': 6, 'finished': True, 'data_checked': True},
    {'id': 7, 'finished': True, 'data_checked': True},
    {'id': 8, 'finished': True, 'data_checked': False},   # bonus not final yet
    {'id': 9, 'finished': False, 'data_checked': False},
]


def test_recap_only_final_gws_with_snapshot_and_no_recap():
    assert t.gws_needing_recap(EVENTS, snapshot_gws={6, 7, 8}, recap_gws={6}) == [7]


def test_no_snapshot_means_no_recap():
    """No backfill: a GW without a pre-deadline snapshot is never recapped."""
    assert t.gws_needing_recap(EVENTS, snapshot_gws=set(), recap_gws=set()) == []


# --- DB store -------------------------------------------------------------

class _FakeDB:
    def __init__(self):
        self.rows = {}

    def write(self, sql, params):
        assert 'gw_pregw_snapshot' in sql and 'season' in sql
        season, gw, captured_at, deadline, data = params
        self.rows[(season, gw)] = {'data': data, 'captured_at': captured_at}

    def query(self, sql, params):
        assert 'gw_pregw_snapshot' in sql and 'season' in sql
        if 'SELECT gameweek' in sql:
            return [{'gameweek': g} for (s, g) in self.rows if s == params[0]]
        row = self.rows.get(tuple(params))
        return [{'data': row['data']}] if row else []


@pytest.fixture
def db(monkeypatch):
    fake = _FakeDB()
    monkeypatch.setattr(t, '_db_write', fake.write)
    monkeypatch.setattr(t, '_db_query', fake.query)
    return fake


def test_store_and_load_round_trip(db):
    data = {'gameweek': 8, 'deadline': '2026-10-23T17:30:00Z', 'captain_candidates': [{'name': 'Haaland'}]}
    t.store_pregw('2026-27', 8, data, captured_at=DL - timedelta(hours=3))
    assert t.load_pregw('2026-27', 8)['captain_candidates'] == [{'name': 'Haaland'}]
    assert t.load_pregw('2025-26', 8) is None          # season-scoped
    assert t.snapshot_gameweeks('2026-27') == {8}


def test_store_refuses_after_deadline(db):
    data = {'gameweek': 8, 'deadline': '2026-10-23T17:30:00Z'}
    with pytest.raises(t.SnapshotAfterDeadline):
        t.store_pregw('2026-27', 8, data, captured_at=DL + timedelta(minutes=5))
    assert db.rows == {}


# --- captain log pool -----------------------------------------------------

def test_captain_pool_is_top_owned_mids_and_forwards():
    players = [
        {'id': 1, 'element_type': 4, 'selected_by_percent': '70.0'},
        {'id': 2, 'element_type': 2, 'selected_by_percent': '90.0'},   # defender: excluded
        {'id': 3, 'element_type': 3, 'selected_by_percent': '40.0'},
        {'id': 4, 'element_type': 3, 'selected_by_percent': '55.5'},
        {'id': 5, 'element_type': 1, 'selected_by_percent': '80.0'},   # keeper: excluded
    ]
    assert t.captain_pool(players, size=2) == [1, 4]


def test_log_captain_scores_calls_ranker(monkeypatch):
    calls = []

    class _Svc:
        def rank_candidates(self, ids, gw, season):
            calls.append((ids, gw, season))
            return ids

    monkeypatch.setattr(t, '_captain_service', lambda: _Svc())
    players = [{'id': 1, 'element_type': 4, 'selected_by_percent': '70.0'}]
    assert t.log_captain_scores(players, 8, '2026-27') == 1
    assert calls == [([1], 8, '2026-27')]


# --- pipeline uses the DB store -------------------------------------------

def test_pipeline_load_prefers_db(monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(t, 'load_pregw', lambda season, gw: {'gameweek': gw, 'source': 'db'})
    assert pipeline.load_pregw_snapshot(8)['source'] == 'db'


def test_pipeline_load_falls_back_to_file(monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(t, 'load_pregw', lambda season, gw: None)
    (tmp_path / 'gw8_pregw.json').write_text('{"gameweek": 8, "source": "file"}')
    assert pipeline.load_pregw_snapshot(8)['source'] == 'file'


def test_pipeline_save_writes_db_and_file(monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline, 'DATA_DIR', str(tmp_path))
    stored = []
    monkeypatch.setattr(t, 'store_pregw', lambda season, gw, data, **kw: stored.append((season, gw)))
    pipeline.save_pregw_snapshot(8, {'gameweek': 8, 'deadline': '2099-01-01T00:00:00Z'})
    assert stored and stored[0][1] == 8
    assert (tmp_path / 'gw8_pregw.json').exists()


# --- web trigger reads the DB store, not local files ----------------------

@pytest.fixture
def api(monkeypatch):
    import routes.intel_api as intel_api
    from flask_app import app
    app.config['TESTING'] = True
    monkeypatch.setattr(intel_api, '_check_bearer', lambda: True)
    monkeypatch.setattr(t, '_season', lambda: '2026-27')
    with app.test_client() as c:
        yield c


def test_trigger_pre_reports_existing_db_snapshot(api, monkeypatch):
    monkeypatch.setattr(t, 'snapshot_gameweeks', lambda season: {8})
    resp = api.post('/api/intel/trigger', json={'run_type': 'pre', 'gw': 8})
    assert resp.get_json() == {'status': 'already_exists', 'gw': 8, 'run_type': 'pre'}


def test_trigger_post_needs_db_snapshot(api, monkeypatch):
    monkeypatch.setattr(t, 'snapshot_gameweeks', lambda season: set())
    resp = api.post('/api/intel/trigger', json={'run_type': 'post', 'gw': 8})
    assert resp.status_code == 400
    assert resp.get_json()['error'] == 'pre_gw_snapshot_missing'


def test_trigger_post_reports_existing_recap(api, monkeypatch):
    monkeypatch.setattr(t, 'snapshot_gameweeks', lambda season: {8})
    monkeypatch.setattr(t, 'recap_gameweeks', lambda season: {8})
    resp = api.post('/api/intel/trigger', json={'run_type': 'post', 'gw': 8})
    assert resp.get_json() == {'status': 'already_exists', 'gw': 8, 'run_type': 'post'}


def test_trigger_post_success_response(api, monkeypatch):
    import intel.pipeline as pl
    import intel.cards as cards
    import routes.intel_api as intel_api
    monkeypatch.setattr(t, 'snapshot_gameweeks', lambda season: {8})
    monkeypatch.setattr(t, 'recap_gameweeks', lambda season: set())
    monkeypatch.setattr(pl, 'run_post', lambda gw_override=None, quiet=False: (8, {}, {'tweet_content': {}}))
    monkeypatch.setattr(cards, 'build_card_for_run', lambda *a: None)
    monkeypatch.setattr(intel_api, '_save_draft', lambda *a: 42)
    monkeypatch.setattr(intel_api, '_notify_and_schedule', lambda *a: None)
    resp = api.post('/api/intel/trigger', json={'run_type': 'post', 'gw': 8})
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json() == {'status': 'ok', 'gw': 8, 'run_type': 'post', 'draft_id': 42}


# --- challenger captures (docs/model_decisions.md D3) ---------------------

class _ChallengerSvc:
    def __init__(self):
        self.inserted, self.refreshed = [], []

    def capture_method_rows(self, gw, season, method, preds, bootstrap, gw_fixtures):
        self.inserted.append((method, dict(preds)))
        return len(preds)

    def refresh_chance(self, gw, season, method, bootstrap):
        self.refreshed.append(method)
        return 7


class _Client:
    def __init__(self, fail=0):
        self.calls, self.fail = 0, fail

    def get_player_summary(self, pid):
        self.calls += 1
        return None if self.calls <= self.fail else {'history': []}

    def get_fixtures(self):
        return [{'id': 1, 'event': 9, 'team_h': 1, 'team_a': 2}]


BOOT = {'elements': [{'id': 1, 'element_type': 4, 'team': 1, 'ep_next': '5.5'},
                     {'id': 2, 'element_type': 2, 'team': 2, 'ep_next': None}]}


@pytest.fixture
def svc(monkeypatch):
    s = _ChallengerSvc()
    monkeypatch.setattr(t, '_prediction_service', lambda: s)
    return s


def test_ep_next_capture_refused_after_deadline(svc):
    with pytest.raises(t.SnapshotAfterDeadline):
        t.capture_ep_next(9, '2026-27', DL, BOOT, [], clock=lambda: DL)
    assert svc.inserted == []
    assert t.capture_ep_next(9, '2026-27', DL, BOOT, [], clock=lambda: DL - timedelta(hours=1)) == 1
    assert svc.inserted == [('fpl_ep_next', {1: 5.5})]


def test_xg_minutes_computed_once_then_only_chance_refreshed(svc, monkeypatch):
    monkeypatch.setattr(t, 'method_captured', lambda season, gw, method: True)
    client = _Client()
    n = t.capture_xg_minutes(9, '2026-27', DL, BOOT, [], client=client,
                             clock=lambda: DL - timedelta(hours=1))
    assert (n, svc.refreshed, client.calls, svc.inserted) == (7, ['xg_minutes_v1'], 0, [])


def test_xg_minutes_refused_if_deadline_passes_during_fetch(svc, monkeypatch):
    monkeypatch.setattr(t, 'method_captured', lambda season, gw, method: False)
    times = iter([DL - timedelta(minutes=3), DL + timedelta(minutes=3)])
    with pytest.raises(t.SnapshotAfterDeadline):
        t.capture_xg_minutes(9, '2026-27', DL, BOOT, [], client=_Client(), clock=lambda: next(times))
    assert svc.inserted == []


def test_history_fetch_aborts_when_too_many_fail():
    elements = [{'id': i} for i in range(100)]
    assert len(t.fetch_histories(_Client(fail=2), elements)) == 98
    with pytest.raises(RuntimeError):
        t.fetch_histories(_Client(fail=3), elements)


def test_one_challenger_failing_does_not_stop_the_other(svc, monkeypatch, capsys):
    monkeypatch.setattr(t, '_fpl_client', lambda: _Client())
    monkeypatch.setattr(t, 'capture_ep_next', lambda *a, **k: 1 / 0)
    monkeypatch.setattr(t, 'capture_xg_minutes', lambda *a, **k: 300)
    monkeypatch.setattr(t, 'capture_xg_minutes_v2', lambda *a, **k: 300)
    assert t.capture_challengers(9, '2026-27', DL, BOOT) == ['fpl_ep_next']
    out = capsys.readouterr().out
    assert '::warning::GW9 challenger fpl_ep_next' in out and 'xg_minutes_v1: 300' in out


def test_challenger_with_no_rows_counts_as_failed(svc, monkeypatch):
    monkeypatch.setattr(t, '_fpl_client', lambda: _Client())
    monkeypatch.setattr(t, 'capture_ep_next', lambda *a, **k: 0)
    monkeypatch.setattr(t, 'capture_xg_minutes', lambda *a, **k: 300)
    monkeypatch.setattr(t, 'capture_xg_minutes_v2', lambda *a, **k: 300)
    assert t.capture_challengers(9, '2026-27', DL, BOOT) == ['fpl_ep_next']



def test_xg_v2_capture_uses_history_past_and_previous_season(svc, monkeypatch):
    monkeypatch.setattr(t, 'method_captured', lambda season, gw, method: False)
    seen = {}

    def fake_v2(histories, past, positions, teams, fixtures, gw, deadline, prior_season):
        seen.update(past=past, prior=prior_season)
        return {1: 4.2}

    monkeypatch.setattr('services.xp_models.xg_minutes_v2', fake_v2)
    summaries = {1: {'history': [], 'history_past': [{'season_name': '2025/26'}]}}
    n = t.capture_xg_minutes_v2(9, '2026-27', DL, BOOT, [], summaries_fn=lambda: summaries,
                                clock=lambda: DL - timedelta(hours=1))
    assert n == 1 and svc.inserted == [('xg_minutes_v2', {1: 4.2})]
    assert seen == {'past': {1: [{'season_name': '2025/26'}]}, 'prior': '2025/26'}


def test_xg_v2_computed_once_then_only_chance_refreshed(svc, monkeypatch):
    monkeypatch.setattr(t, 'method_captured', lambda season, gw, method: True)
    n = t.capture_xg_minutes_v2(9, '2026-27', DL, BOOT, [], summaries_fn=lambda: 1 / 0,
                                clock=lambda: DL - timedelta(hours=1))
    assert (n, svc.refreshed, svc.inserted) == (7, ['xg_minutes_v2'], [])


def test_xg_models_share_one_element_summary_fetch(svc, monkeypatch):
    client = _Client()
    monkeypatch.setattr(t, '_fpl_client', lambda: client)
    monkeypatch.setattr(t, 'method_captured', lambda season, gw, method: False)
    monkeypatch.setattr(t, 'capture_ep_next', lambda *a, **k: 1)
    monkeypatch.setattr('services.xp_models.xg_minutes_v2', lambda *a, **k: {1: 1.0})
    future = datetime.now(timezone.utc) + timedelta(days=1)
    failed = t.capture_challengers(9, '2026-27', future, BOOT)
    assert failed == ['xg_minutes_v1']  # v1: empty histories -> no rows; v2 stubbed
    assert client.calls == len(BOOT['elements'])  # one fetch for both models


# --- model scoring (post job) ---------------------------------------------

def test_scores_only_final_gws_with_challengers_not_yet_scored():
    events = [{'id': 9, 'finished': True, 'data_checked': True},
              {'id': 10, 'finished': True, 'data_checked': True},
              {'id': 11, 'finished': True, 'data_checked': False},
              {'id': 12, 'finished': True, 'data_checked': True}]
    assert t.gws_needing_scores(events, challenger_gws={10, 11, 12}, scored_gws={12}) == [10]


def test_scoring_failure_is_a_warning(monkeypatch, capsys):
    events = [{'id': 10, 'finished': True, 'data_checked': True, 'deadline_time': '2026-11-06T18:30:00Z'}]
    monkeypatch.setattr(t, 'challenger_gameweeks', lambda season: {10})
    monkeypatch.setattr(t, 'scored_gameweeks', lambda season: set())
    monkeypatch.setattr(t, '_fpl_client', lambda: type('C', (), {'get_gw_live': lambda self, gw: {}})())
    assert t.score_models_job(events, '2026-27') == []
    assert '::warning::GW10 model scoring failed' in capsys.readouterr().out
