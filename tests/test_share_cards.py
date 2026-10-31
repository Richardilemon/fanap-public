"""
Tests for the shareable card layer (services/share_cards.py).

SVG-builder + token tests run anywhere; the PNG render test is skipped unless
cairosvg (and system Cairo) is installed.
"""
import os
import sys

import pytest
from flask import Flask

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services import share_cards


@pytest.fixture
def app_ctx():
    """Minimal app context so sign/load can read current_app.secret_key."""
    app = Flask(__name__)
    app.secret_key = 'test-secret-key-for-share-cards-1234567890'
    with app.app_context():
        yield app


# --- sample payloads --------------------------------------------------------
SCORE = {'score': 84, 'grade': 'A', 'xp_per_gw': 62.4,
         'num_premiums': 3, 'differential_count': 2, 'free_transfers': 1}
DNA = {'archetype_name': 'The Maverick', 'tagline': 'Zig when others zag',
       'confidence': 1.0, 'patience_class': 'Patient', 'quick_sells_pct': 37.0}
CAPTAIN = {'a_name': 'Salah', 'b_name': 'Haaland', 'a_win_pct': 58.0, 'b_win_pct': 42.0,
           'winner_name': 'Salah', 'winner_win_pct': 58.0, 'winner_exp_pts': 12.4,
           'winner_haul': 0.31}
DQ = {'avg_score': 59, 'total_decisions': 19, 'patience_class': 'Patient',
      'quick_sells_pct': 37.0}
TRACK_RECORD = {'sample_size': 4316, 'mae': 2.0, 'bias': 0.1,
                'first_gw': 26, 'last_gw': 38, 'gw_count': 13}
RECAP = {'gameweek': 30, 'captain_name': 'Salah', 'actual_points': 13,
         'verdict': 'Good Decision + Good Outcome', 'season_mae': 2.1}
SQUAD = {'formation': '3-4-3', 'total_xp': 71.2, 'total_cost': 99.5,
         'mode': 'template', 'captain_name': 'Haaland', 'avg_ownership': 28.0}


@pytest.mark.parametrize('ctype,payload,hero', [
    ('fanap-score', SCORE, 'A'),
    ('dna', DNA, 'The Maverick'),
    ('captain', CAPTAIN, 'Salah'),
    ('decision-quality', DQ, '59'),
    ('track-record', TRACK_RECORD, '2.0'),
    ('recap', RECAP, 'Salah'),
    ('squad', SQUAD, '3-4-3'),
])
def test_builder_includes_hero_wordmark_and_url(ctype, payload, hero):
    svg = share_cards.build_svg(ctype, payload)
    assert svg.startswith('<svg')
    assert hero in svg                 # the hero value is present
    assert 'fanap.sbs' in svg          # url baked into the image
    assert '>fanap<' in svg            # wordmark baked in


def test_builder_includes_supporting_stats():
    svg = share_cards.build_svg('fanap-score', SCORE)
    for label in ('xP / GW', 'Premiums', 'Differentials', 'Free transfers'):
        assert label in svg


def test_unknown_card_type_raises():
    with pytest.raises(ValueError):
        share_cards.build_svg('nope', {})


def test_token_roundtrip(app_ctx):
    token = share_cards.sign_payload(DNA)
    assert share_cards.load_token(token) == DNA


def test_tampered_or_empty_token_rejected(app_ctx):
    token = share_cards.sign_payload(DNA)
    assert share_cards.load_token(token[:-3] + 'xyz') is None
    assert share_cards.load_token('') is None
    assert share_cards.load_token('garbage') is None


def test_render_png_signature():
    pytest.importorskip('cairosvg')
    png = share_cards.render_png(share_cards.build_svg('dna', DNA))
    assert png[:8] == b'\x89PNG\r\n\x1a\n'
    assert len(png) > 1000


REPORT = {
    'gameweek': 9, 'team_name': 'Lucky FC', 'status': 'graded', 'reconstructed': False,
    'result': {'decisions_xp': 1.84, 'luck_pts': -6.5, 'hit_cost': 0, 'chip': None,
               'not_graded': 0,
               'captain': {'element': 1, 'benchmark_xp': 7.2, 'best_element': 2,
                           'best_xp': 8.1, 'best_actual': 9, 'gap': -0.9, 'armband_element': 1,
                           'armband_actual': 2, 'luck': -5.2, 'extra': 1},
               'transfers': [{'element_in': 3, 'element_out': 4, 'graded': True,
                              'process': 0.6, 'luck': -2.0, 'actual_diff': -1,
                              'actual_in': 3, 'actual_out': 4}]},
    'summary': {'luck': 'Unlucky', 'you': 0, 'fanap': 1, 'draws': 0,
                'calls': [{'kind': 'captain', 'you': 1, 'fanap': 2, 'you_pts': 2,
                           'fanap_pts': 9, 'winner': 'fanap'}]},
    'names': {'1': 'Haaland', '2': 'Salah', '3': 'Saka', '4': 'Mbeumo'},
}


def test_report_card_builder():
    svg = share_cards.build_svg('report-card', REPORT)
    for text in ('GW9 REPORT CARD', 'Unlucky', '−6.5 pts', 'You 0–1 fanap',
                 'Haaland', 'Salah', 'Lucky FC', 'fanap.sbs/report-card'):
        assert text in svg
    assert '>Decisions<' not in svg and '+1.8 xP' not in svg  # no decisions grade


def test_report_card_without_disagreements_says_so():
    p = dict(REPORT, summary=dict(REPORT['summary'], calls=[], you=0, fanap=0))
    assert 'You and fanap agreed' in share_cards.build_svg('report-card', p)


def test_report_card_marks_reconstructed():
    assert 'rebuilt' in share_cards.build_svg('report-card', dict(REPORT, reconstructed=True))


def test_team_name_escaped_and_truncated():
    p = dict(REPORT, team_name='<script>' + 'x' * 60 + ' 🦊')
    svg = share_cards.build_svg('report-card', p)
    assert '<script>' not in svg and '&lt;script&gt;' in svg
    assert 'x' * 40 not in svg


def test_long_captain_names_truncated():
    long_name = 'Trent Alexander-Arnold'  # 23 chars, >18
    p = dict(REPORT, names={'1': long_name, '2': 'Bruno Fernandes'})
    svg = share_cards.build_svg('report-card', p)
    assert long_name not in svg
    assert 'Trent Alexander-A…' in svg


def test_reconstructed_label_positioned_at_y540():
    p = dict(REPORT, reconstructed=True)
    svg = share_cards.build_svg('report-card', p)
    assert 'y="540"' in svg
    assert 'rebuilt' in svg


def test_agreement_by_element_id_not_name():
    p = dict(REPORT, names={}, result=dict(REPORT['result'],
                                           captain={'element': 1, 'best_element': 2}))
    svg = share_cards.build_svg('report-card', p)
    assert 'fanap agreed' not in svg
