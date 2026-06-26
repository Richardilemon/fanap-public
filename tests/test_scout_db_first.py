"""
Scout DB-first coverage: fixture + single-player branches answer from the DB
(no AI), and the off-season guard returns a canned reply instead of calling AI.
Network/DB are stubbed; runs inside a Flask request context for session access.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

import routes.scout as scout
from flask_app import app


def test_detect_query_type_player_and_fixture():
    assert scout.detect_query_type('how good is Saka right now?') == 'player'
    assert scout.detect_query_type('tell me about Palmer') == 'player'
    assert scout.detect_query_type('best fixtures over the next few GWs') == 'fixture'
    assert scout.detect_query_type('who should I captain') == 'captain'


def test_fixture_branch_answers_from_fdr(monkeypatch):
    class _Svc:
        def get_fixture_difficulty_matrix(self, n):
            return {'teams': [
                {'short_name': 'ARS', 'fixtures': [{'opponent': 'LUT', 'difficulty': 2}]},
                {'short_name': 'MCI', 'fixtures': [{'opponent': 'LIV', 'difficulty': 5}]},
            ]}
    monkeypatch.setattr(scout, 'get_fpl_service', lambda: _Svc())
    monkeypatch.setattr(scout, 'cached_data', lambda key, fn: fn())
    with app.test_request_context():
        out = scout.generate_algorithmic_response('fixture', 'best fixtures?')
    assert out and 'Fixture outlook' in out and 'ARS' in out and 'MCI' in out


def test_player_branch_returns_card_without_ai(monkeypatch):
    monkeypatch.setattr(scout, 'get_fpl_service', lambda: object())   # not used on this path; avoid DB
    monkeypatch.setattr(scout, 'find_player_by_name', lambda n: {'id': 99} if n else None)
    monkeypatch.setattr(scout, '_format_player_card', lambda pid: 'CARD:%d' % pid)
    with app.test_request_context():
        out = scout.generate_algorithmic_response('player', 'tell me about Saka')
    assert out == 'CARD:99'


def test_offseason_guard_short_circuits_ai(monkeypatch):
    # No algorithmic answer, season is off → canned message, never reaches AI.
    monkeypatch.setattr(scout, 'generate_algorithmic_response', lambda qt, msg: None)
    monkeypatch.setattr(scout, 'cached_data', lambda key, fn: {})
    import services.season as season
    monkeypatch.setattr(season, 'is_offseason', lambda bs: True)
    # Make any accidental AI call obvious by removing the key.
    monkeypatch.setattr(scout, 'ANTHROPIC_API_KEY', None)
    with app.test_request_context():
        out = scout.generate_ai_response('what should my team look like?', [])
    assert "season isn't running" in out and '/gw1-squad' in out
