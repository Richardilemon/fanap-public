"""
Tests for the season captain-call scorecard (get_captain_call_scorecard).
DB is mocked; verifies extraction order, hit-rate, JSON-string handling, empty.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.prediction_feedback import get_prediction_feedback_service


def _call(name, pts, verdict):
    # captain_results[0] is the ranked #1; only its fields matter here.
    return [{'name': name, 'actual_points': pts, 'verdict': verdict, 'captain_score': 80}]


def test_scorecard_extracts_calls_and_hit_rate(monkeypatch):
    rows = [
        {'gameweek': 26, 'captain_results': _call('Salah', 12, 'Good Decision + Good Outcome')},
        # captain_results delivered as a JSON string (JSONB round-trip)
        {'gameweek': 27, 'captain_results': json.dumps(_call('Haaland', 2, 'Good Decision + Bad Outcome'))},
        {'gameweek': 28, 'captain_results': _call('Palmer', 9, 'Bad Decision + Good Outcome')},
        {'gameweek': 29, 'captain_results': []},  # no pick → skipped
    ]
    svc = get_prediction_feedback_service()
    monkeypatch.setattr(svc, 'execute_query', lambda q, p=None: rows)

    sc = svc.get_captain_call_scorecard('2025-26')
    assert sc['total'] == 3                      # GW29 (empty) skipped
    assert [c['gameweek'] for c in sc['calls']] == [26, 27, 28]
    assert sc['calls'][0]['name'] == 'Salah' and sc['calls'][0]['good_outcome'] is True
    assert sc['calls'][1]['good_outcome'] is False   # bad outcome
    assert sc['calls'][2]['good_outcome'] is True
    assert sc['good'] == 2
    assert sc['hit_rate'] == round(100 * 2 / 3)


def test_scorecard_empty(monkeypatch):
    svc = get_prediction_feedback_service()
    monkeypatch.setattr(svc, 'execute_query', lambda q, p=None: [])
    sc = svc.get_captain_call_scorecard('2026-27')
    assert sc == {'calls': [], 'good': 0, 'total': 0, 'hit_rate': None, 'tracked_from': None}


def test_scorecard_reports_first_tracked_gw(monkeypatch):
    """The Track Record page says "tracked from GW{n}" rather than implying
    earlier GWs were graded (2026-27 GW1-7 had no pre-deadline snapshot)."""
    rows = [
        {'gameweek': 8, 'captain_results': _call('Haaland', 13, 'Good Decision + Good Outcome')},
        {'gameweek': 9, 'captain_results': _call('Salah', 2, 'Good Decision + Bad Outcome')},
    ]
    svc = get_prediction_feedback_service()
    monkeypatch.setattr(svc, 'execute_query', lambda q, p=None: rows)
    assert svc.get_captain_call_scorecard('2026-27')['tracked_from'] == 8
