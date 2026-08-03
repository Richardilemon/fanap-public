"""Regression tests for scripts.fpl_api_parsers season handling.

Guards against the hardcoded ``season = "2025-26"`` literal that caused the
2026-27 rollover fixtures to be written into the 2025-26 bucket (see
docs/season_rollover.md). Season must be derived, never hardcoded.
"""
import re
import inspect

import scripts.fpl_api_parsers as parsers_module
from scripts.fpl_api_parsers import (
    parse_fpl_fixtures,
    parse_fpl_teams,
    parse_fpl_players,
    parse_fpl_player_gameweek_stats_with_names,
)
from scripts.utils.infer_season import infer_season

# Tuple index of the season field in each parser's output.
FIXTURE_SEASON_IDX = 2
TEAM_SEASON_IDX = 4
PLAYER_SEASON_IDX = 8
GW_STAT_SEASON_IDX = 0


def test_parse_fpl_fixtures_derives_season_from_kickoff():
    """A fixture's season follows its kickoff date, not a hardcoded literal."""
    fixtures = [
        {  # 2026-27 opener
            'id': 1, 'code': 2645195, 'event': 1,
            'kickoff_time': '2026-08-21T19:00:00Z',
            'team_h': 1, 'team_a': 2,
            'team_h_score': None, 'team_a_score': None,
            'team_h_difficulty': 3, 'team_a_difficulty': 2,
        },
        {  # mid 2025-26 season
            'id': 99, 'code': 2600001, 'event': 5,
            'kickoff_time': '2025-09-20T14:00:00Z',
            'team_h': 3, 'team_a': 4,
            'team_h_score': 1, 'team_a_score': 1,
            'team_h_difficulty': 2, 'team_a_difficulty': 4,
        },
    ]
    parsed = parse_fpl_fixtures(fixtures)
    seasons = {row[0]: row[FIXTURE_SEASON_IDX] for row in parsed}
    assert seasons[1] == '2026-27'
    assert seasons[99] == '2025-26'


def test_parse_fpl_fixtures_null_kickoff_falls_back_to_current():
    """A TBD fixture (null kickoff) must not crash; falls back to current season."""
    fixtures = [{
        'id': 500, 'code': 2645999, 'event': None,
        'kickoff_time': None,
        'team_h': 1, 'team_a': 2,
        'team_h_score': None, 'team_a_score': None,
        'team_h_difficulty': None, 'team_a_difficulty': None,
    }]
    parsed = parse_fpl_fixtures(fixtures)
    assert parsed[0][FIXTURE_SEASON_IDX] == infer_season()


def test_parse_fpl_teams_uses_current_season():
    bootstrap = {'teams': [{'id': 1, 'code': 3, 'name': 'Arsenal', 'short_name': 'ARS'}]}
    parsed = parse_fpl_teams(bootstrap)
    assert parsed[0][TEAM_SEASON_IDX] == infer_season()


def test_parse_fpl_players_uses_current_season():
    bootstrap = {'elements': [{
        'id': 1, 'first_name': 'A', 'second_name': 'B', 'web_name': 'AB',
        'team': 1, 'element_type': 3, 'now_cost': 55, 'total_points': 0,
    }]}
    parsed = parse_fpl_players(bootstrap)
    assert parsed[0][PLAYER_SEASON_IDX] == infer_season()


def test_parse_fpl_player_gameweek_stats_derives_season_from_kickoff():
    """Each gameweek record's season follows its own kickoff date."""
    player_stats = [{
        'player_id': 1,
        'history': [
            {'round': 1, 'kickoff_time': '2026-08-21T19:00:00Z', 'minutes': 90},
            {'round': 5, 'kickoff_time': '2025-09-20T14:00:00Z', 'minutes': 45},
        ],
    }]
    name_map = {1: 'Test Player'}
    records = parse_fpl_player_gameweek_stats_with_names(player_stats, name_map)
    seasons = {rec[1]: rec[GW_STAT_SEASON_IDX] for rec in records}  # gameweek -> season
    assert seasons[1] == '2026-27'
    assert seasons[5] == '2025-26'


def test_no_hardcoded_season_literal_anywhere_in_parser_module():
    """Guard: NO function in the parser module may hardcode a YYYY-YY season.

    Scans the whole module source (not a hand-picked list) so a new parser or
    helper can't reintroduce the rollover-corruption bug unnoticed. The 2019-20
    COVID-season conditional lives in a different module and is not scanned here.
    """
    src = inspect.getsource(parsers_module)
    hits = re.findall(r'''season\s*=\s*["']\d{4}-\d{2}["']''', src)
    assert not hits, f"parser module hardcodes season literal(s): {hits}"
