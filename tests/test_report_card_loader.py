# tests/test_report_card_loader.py
from datetime import datetime, timedelta, timezone

import pytest

from services import report_card_loader as L

DL = {g: datetime(2026, 8, 1, tzinfo=timezone.utc) + timedelta(days=7 * g) for g in range(1, 12)}
BOOT = {'events': [
    {'id': g, 'finished': g <= 9, 'data_checked': g <= 8,
     'deadline_time': DL[g].strftime('%Y-%m-%dT%H:%M:%SZ')} for g in range(1, 12)],
    'elements': [{'id': i, 'web_name': f'P{i}'} for i in range(1, 60)]}


class FakeClient:
    def __init__(self, started=1, fail_picks_gw=None):
        self.started, self.fail_picks_gw, self.calls = started, fail_picks_gw, []

    def get_team_info(self, team_id):
        self.calls.append('entry')
        return {'name': 'Lucky FC', 'started_event': self.started,
                'player_first_name': 'Real', 'player_last_name': 'Name'}

    def get_team_transfers(self, team_id):
        self.calls.append('transfers')
        return [{'event': 3, 'element_in': 3, 'element_out': 50}]

    def get_team_picks(self, team_id, gw):
        self.calls.append(f'picks{gw}')
        if gw == self.fail_picks_gw:
            return None
        return {'active_chip': None, 'entry_history': {'event_transfers_cost': 0},
                'picks': [{'element': i, 'position': i, 'is_captain': i == 2,
                           'is_vice_captain': i == 1, 'multiplier': 1} for i in range(1, 16)]}

    def get_gw_live(self, gw):
        self.calls.append(f'live{gw}')
        return {i: {'total_points': i % 7, 'minutes': 90} for i in range(1, 60)}


@pytest.fixture
def db(monkeypatch):
    store = {'cache': {}, 'writes': [], 'snap': {}}

    def execute(sql, params=None):
        if 'FROM report_cards' in sql:
            return [{'gameweek': g, 'payload': p} for g, p in store['cache'].items()]
        if 'FROM prediction_snapshots' in sql and 'DISTINCT gameweek' in sql:
            assert 'season' in sql and 'prediction_method' in sql
            return [{'gameweek': g} for g in params[1] if store['snap'].get(g)]
        if 'FROM prediction_snapshots' in sql:
            return store['snap'].get(params[1], [])
        raise AssertionError(sql)

    monkeypatch.setattr(L, 'execute', execute)
    monkeypatch.setattr(L, 'execute_write', lambda sql, params=None: store['writes'].append(params))
    L._LIVE_CACHE.clear()
    return store


def snap(method, created, n=60):
    return [{'player_id': i, 'predicted_points': 5.0 + i / 10, 'chance_of_playing': None,
             'prediction_method': method, 'created_at': created} for i in range(1, n)]


def test_final_gameweeks_excludes_gw1_and_unchecked():
    assert L.final_gameweeks(BOOT) == [2, 3, 4, 5, 6, 7, 8]


def test_live_on_time_preferred(db):
    on_time = (DL[8] - timedelta(hours=2)).replace(tzinfo=None)
    db['snap'][8] = snap('ppg_x_fdr', on_time) + snap('ppg_x_fdr_reconstructed', on_time)
    xp, chance, rebuilt = L.load_xp('2026-27', 8, DL[8])
    assert not rebuilt and xp[1] == pytest.approx(5.1)


def test_late_live_snapshot_falls_back_to_reconstructed(db):
    late = (DL[2] + timedelta(hours=1)).replace(tzinfo=None)
    rows = snap('ppg_x_fdr', late)
    rows += [dict(r, prediction_method='ppg_x_fdr_reconstructed', predicted_points=1.0)
             for r in snap('ppg_x_fdr_reconstructed', late)]
    db['snap'][2] = rows
    xp, _, rebuilt = L.load_xp('2026-27', 2, DL[2])
    assert rebuilt and xp[1] == 1.0


def test_no_predictions_returns_none(db):
    assert L.load_xp('2026-27', 5, DL[5]) is None


def _all_snaps(db):
    for g in range(2, 9):
        db['snap'][g] = snap('ppg_x_fdr' if g == 8 else 'ppg_x_fdr_reconstructed',
                             (DL[g] - timedelta(hours=1)).replace(tzinfo=None))


def test_full_season_graded_and_cached_with_team_name_only(db):
    _all_snaps(db)
    cards = L.get_season_cards(123, '2026-27', BOOT, FakeClient())
    assert sorted(cards) == [2, 3, 4, 5, 6, 7, 8]
    assert cards[8]['status'] == 'graded' and not cards[8]['reconstructed']
    assert cards[3]['reconstructed']
    assert cards[3]['result']['transfers'][0]['element_out'] == 50
    assert len(db['writes']) == 7
    blob = repr(cards) + repr(db['writes'])
    assert 'Real' not in blob and 'Name' not in blob
    assert cards[2]['team_name'] == 'Lucky FC'


def test_cached_gameweeks_make_no_fpl_calls(db):
    _all_snaps(db)
    db['cache'] = {g: {'gameweek': g, 'status': 'graded'} for g in range(2, 9)}
    client = FakeClient()
    cards = L.get_season_cards(123, '2026-27', BOOT, client)
    assert client.calls == [] and len(cards) == 7 and db['writes'] == []


def test_fpl_failure_writes_nothing(db):
    _all_snaps(db)
    with pytest.raises(L.FPLUnavailable):
        L.get_season_cards(123, '2026-27', BOOT, FakeClient(fail_picks_gw=6))
    assert db['writes'] == []


def test_gameweeks_before_started_event_are_not_played(db):
    _all_snaps(db)
    client = FakeClient(started=5)
    cards = L.get_season_cards(123, '2026-27', BOOT, client)
    assert [cards[g]['status'] for g in (2, 3, 4)] == ['not_played'] * 3
    assert not any(c in client.calls for c in ('picks2', 'picks3', 'picks4'))
    assert cards[5]['status'] == 'graded'


def test_no_predictions_is_not_cached(db):
    _all_snaps(db)
    del db['snap'][4]
    cards = L.get_season_cards(123, '2026-27', BOOT, FakeClient())
    assert cards[4]['status'] == 'no_predictions'
    assert len(db['writes']) == 6


def test_no_predictions_gw_makes_no_picks_or_transfer_calls(db):
    _all_snaps(db)
    db['snap'] = {8: db['snap'][8]}
    client = FakeClient()
    cards = L.get_season_cards(123, '2026-27', BOOT, client)
    assert all(cards[g]['status'] == 'no_predictions' for g in range(2, 8))
    assert not any(c.startswith('picks') and c != 'picks8' for c in client.calls)
    assert cards[2]['team_name'] == 'Lucky FC'


def test_only_no_prediction_gws_missing_makes_no_fpl_calls(db):
    _all_snaps(db)
    db['cache'] = {g: {'gameweek': g, 'status': 'graded', 'team_name': 'Lucky FC'}
                   for g in (2, 3, 5, 6, 7, 8)}
    del db['snap'][4]
    client = FakeClient()
    cards = L.get_season_cards(123, '2026-27', BOOT, client)
    assert client.calls == [] and db['writes'] == []
    assert cards[4]['status'] == 'no_predictions' and cards[4]['team_name'] == 'Lucky FC'


def test_nothing_cached_nothing_predicted_fetches_entry_only(db):
    client = FakeClient()
    cards = L.get_season_cards(123, '2026-27', BOOT, client)
    assert client.calls == ['entry']
    assert all(c['status'] == 'no_predictions' and c['team_name'] == 'Lucky FC'
               for c in cards.values())


def test_gameweeks_with_predictions_helper(db):
    _all_snaps(db)
    del db['snap'][4]
    assert L.gameweeks_with_predictions('2026-27', [2, 3, 4]) == {2, 3}
    assert L.gameweeks_with_predictions('2026-27', []) == set()


def test_unknown_team(db, monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(client, 'get_team_info', lambda team_id: None)
    monkeypatch.setattr(L, '_entry_is_missing', lambda team_id: True)
    with pytest.raises(L.TeamNotFound):
        L.get_season_cards(999999999, '2026-27', BOOT, client)


def test_entry_failure_that_is_not_404_is_fpl_unavailable(db, monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(client, 'get_team_info', lambda team_id: None)
    monkeypatch.setattr(L, '_entry_is_missing', lambda team_id: False)
    with pytest.raises(L.FPLUnavailable):
        L.get_season_cards(123, '2026-27', BOOT, client)
    assert db['writes'] == []


def test_live_snapshot_with_one_post_deadline_row_falls_back(db):
    before = (DL[2] - timedelta(hours=2)).replace(tzinfo=None)
    after = (DL[2] + timedelta(hours=1)).replace(tzinfo=None)
    live = snap('ppg_x_fdr', before)
    live[0]['created_at'] = after
    rows = live + [dict(r, predicted_points=1.0) for r in snap('ppg_x_fdr_reconstructed', before)]
    db['snap'][2] = rows
    xp, _, rebuilt = L.load_xp('2026-27', 2, DL[2])
    assert rebuilt and xp[1] == 1.0


def test_nothing_graded_gameweek_has_no_summary(db):
    _all_snaps(db)
    db['snap'][5] = [r for r in db['snap'][5] if r['player_id'] != 2]   # captain unpredicted
    cards = L.get_season_cards(123, '2026-27', BOOT, FakeClient())
    assert cards[5]['status'] == 'graded' and cards[5]['summary'] is None
    assert cards[5]['result']['captain'] is None
    assert cards[4]['summary'] is not None          # GW3 has the transfer; GW4 has a captain
