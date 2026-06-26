"""
Tests for the per-player availability summary (pure; no DB/network).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.player_availability import signals_by_element_id, summarize_availability


def test_fully_fit_hidden():
    a = summarize_availability('a', None, None)
    assert a['show'] is False and a['state'] == 'ok'
    assert summarize_availability('a', 100, None)['show'] is False


def test_doubt_from_status_and_chance():
    a = summarize_availability('d', 75, None)
    assert a['show'] and a['state'] == 'warn' and a['short'] == '75%'
    b = summarize_availability('a', 50, None)
    assert b['state'] == 'warn' and b['pct'] == 50


def test_injured_and_suspended():
    inj = summarize_availability('i', None, None)
    assert inj['state'] == 'out' and inj['label'] == 'Out'
    sus = summarize_availability('s', None, None)
    assert sus['state'] == 'out' and sus['label'] == 'Suspended' and sus['short'] == 'SUS'


def test_signal_drives_state():
    rot = summarize_availability('a', 100, {'signal': 'rotation_risk'})
    assert rot['state'] == 'warn' and rot['short'] == 'ROT'
    ret = summarize_availability('a', None, {'signal': 'returning'})
    assert ret['state'] == 'returning' and ret['label'] == 'Returning'
    # a press-conf "injured" overrides an otherwise-fit FPL status
    inj = summarize_availability('a', 100, {'signal': 'injured'})
    assert inj['state'] == 'out'


def test_has_note_from_quote():
    a = summarize_availability('d', 50, {'signal': 'doubt', 'quote': 'slight knock'})
    assert a['has_note'] is True
    b = summarize_availability('d', 50, {'signal': 'doubt'})
    assert b['has_note'] is False


def test_signals_by_element_id_bridges_names():
    elements = [
        {'id': 1, 'web_name': 'Haaland', 'first_name': 'Erling', 'second_name': 'Haaland'},
        {'id': 2, 'web_name': 'Saka', 'first_name': 'Bukayo', 'second_name': 'Saka'},
    ]
    signals = {
        'Erling Haaland': {'signal': 'doubt', 'confidence': 0.7, 'quote': 'knock'},
        'Nobody Here': {'signal': 'injured', 'confidence': 0.9, 'quote': 'x'},
    }
    out = signals_by_element_id(signals, elements)
    assert out.get(1, {}).get('signal') == 'doubt'   # bridged by full name
    assert 2 not in out                              # Saka had no signal
    assert all(isinstance(k, int) for k in out)      # unmatched name dropped
