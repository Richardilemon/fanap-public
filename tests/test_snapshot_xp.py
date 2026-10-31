"""snapshot_xp is the single formula shared by the live capture and the
GW2-7 reconstruction, so it is tested directly with fixed multipliers."""
from unittest.mock import MagicMock

import pytest

from services import prediction_feedback as pf

FDR = {2: 1.3, 3: 1.0, 4: 0.75}.get
FLAT = lambda price: 1.0


def test_single_fixture():
    assert pf.snapshot_xp(5.0, 7.5, [2], FDR, FLAT) == pytest.approx(6.5)


def test_price_tier_applies():
    assert pf.snapshot_xp(5.0, 12.0, [3], FDR, lambda p: 0.92) == pytest.approx(4.6)


def test_double_gameweek_fatigue():
    # sum = 5*1.3 + 5*0.75 = 10.25; scaled by (1 + 0.85) / 2
    assert pf.snapshot_xp(5.0, 7.5, [2, 4], FDR, FLAT) == pytest.approx(10.25 * 1.85 / 2)


@pytest.mark.parametrize('form,fdrs', [(0.0, [3]), (-1.0, [3]), (4.0, [])])
def test_no_prediction(form, fdrs):
    assert pf.snapshot_xp(form, 7.5, fdrs, FDR, FLAT) is None


def test_capture_writes_chance_of_playing(monkeypatch):
    bootstrap = {'elements': [
        {'id': 1, 'web_name': 'A', 'team': 1, 'element_type': 3, 'now_cost': 75,
         'form': '5.0', 'chance_of_playing_next_round': 75},
        {'id': 2, 'web_name': 'B', 'team': 2, 'element_type': 4, 'now_cost': 60,
         'form': '4.0', 'chance_of_playing_next_round': None},
    ]}
    client = MagicMock()
    client.get_bootstrap_static.return_value = bootstrap
    client.get_fixtures_by_gameweek.return_value = [
        {'team_h': 1, 'team_a': 2, 'team_h_difficulty': 2, 'team_a_difficulty': 4}]
    monkeypatch.setattr('scripts.fpl_api_client.FPLAPIClient', lambda: client)
    monkeypatch.setattr(pf, '_fdr_multiplier', FDR)
    monkeypatch.setattr(pf, 'get_price_tier_multiplier', FLAT)
    captured = {}
    monkeypatch.setattr(pf.psycopg2.extras, 'execute_values',
                        lambda cur, sql, rows: captured.update(sql=sql, rows=rows))
    svc = pf.PredictionFeedbackService.__new__(pf.PredictionFeedbackService)
    svc.get_connection = MagicMock()

    assert svc.capture_predictions_snapshot(9, '2026-27') == 2
    assert 'chance_of_playing' in captured['sql']
    by_id = {r[2]: r for r in captured['rows']}
    assert by_id[1][-1] == 75
    assert by_id[2][-1] is None
    assert by_id[1][5] == pytest.approx(6.5)
