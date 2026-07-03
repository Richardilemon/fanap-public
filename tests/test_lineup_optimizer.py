"""
Advice-engine tests: point prediction, optimal lineup, chip timing, and the
chip squad builder. Written as characterization tests against the pre-extraction
behavior in routes/my_team.py, now pinning services/lineup_optimizer.py.

get_fdr_multiplier is faked to a fixed map so tests pin the formula shape,
not the DB-tuned multiplier values.
"""
import pytest

import services.lineup_optimizer as engine

predict_player_pts = engine.predict_player_pts
compute_optimal_lineup = engine.compute_optimal_lineup
compute_chip_recommendations = engine.compute_chip_recommendations
detect_gw_scenario = engine.detect_gw_scenario
build_player_pool = engine.build_player_pool
greedy_squad = engine.greedy_squad
optimise_chip_squad = engine.optimise_chip_squad
score_player_freehit = engine.score_player_freehit

FAKE_MULT = {1: 1.3, 2: 1.2, 3: 1.0, 4: 0.85, 5: 0.7}


@pytest.fixture(autouse=True)
def fixed_fdr(monkeypatch):
    monkeypatch.setattr(engine, 'get_fdr_multiplier', lambda fdr: FAKE_MULT.get(fdr, 1.0))


# ---------------------------------------------------------------------------
# predict_player_pts
# ---------------------------------------------------------------------------

def _player(form='5.0', team='ARS', chance=None):
    return {'form': form, 'team': team, 'chance_playing': chance}


def test_predict_single_fixture_is_ppg_times_multiplier():
    fixtures = {'ARS': [{'gameweek': 30, 'difficulty': 2}]}
    assert predict_player_pts(_player('5.0'), fixtures) == 6.0  # 5.0 * 1.2


def test_predict_dgw_applies_185_bonus_not_raw_sum():
    fixtures = {'ARS': [
        {'gameweek': 30, 'difficulty': 2},
        {'gameweek': 30, 'difficulty': 4},
    ]}
    # single-game basis uses the FIRST fixture: 5.0 * 1.2 = 6.0 -> * 1.85
    assert predict_player_pts(_player('5.0'), fixtures) == pytest.approx(11.1)


def test_predict_blank_gameweek_scores_zero():
    fixtures = {'ARS': [{'gameweek': 30, 'difficulty': 3, 'is_bgw': True}]}
    assert predict_player_pts(_player('5.0'), fixtures) == 0.0


def test_predict_no_fixture_data_scores_zero():
    assert predict_player_pts(_player('5.0'), {}) == 0.0


def test_predict_injury_chance_scales_points():
    fixtures = {'ARS': [{'gameweek': 30, 'difficulty': 3}]}
    assert predict_player_pts(_player('4.0', chance=50), fixtures) == 2.0


# ---------------------------------------------------------------------------
# compute_optimal_lineup
# ---------------------------------------------------------------------------

def _squad_player(pid, pos, pts, name=None):
    return {'id': pid, 'name': name or f'P{pid}', 'position': pos,
            'predicted_pts': pts, 'team': 'ARS'}


@pytest.fixture
def full_squad():
    squad = [
        _squad_player(1, 'GKP', 4.0), _squad_player(2, 'GKP', 2.0),
        _squad_player(3, 'DEF', 5.0), _squad_player(4, 'DEF', 4.5),
        _squad_player(5, 'DEF', 4.0), _squad_player(6, 'DEF', 3.0),
        _squad_player(7, 'DEF', 1.0),
        _squad_player(8, 'MID', 8.0), _squad_player(9, 'MID', 7.0),
        _squad_player(10, 'MID', 6.0), _squad_player(11, 'MID', 5.5),
        _squad_player(12, 'MID', 2.0),
        _squad_player(13, 'FWD', 9.0), _squad_player(14, 'FWD', 6.5),
        _squad_player(15, 'FWD', 1.5),
    ]
    return squad


def test_lineup_has_11_starters_and_valid_formation(full_squad):
    result = compute_optimal_lineup(full_squad, current_starting_ids=set())
    assert len(result['starting']) == 11
    assert len(result['bench']) == 4
    d, m, f = (int(x) for x in result['formation'].split('-'))
    assert 3 <= d <= 5 and 2 <= m <= 5 and 1 <= f <= 3
    assert d + m + f == 10  # + 1 GK


def test_lineup_captain_is_highest_predicted(full_squad):
    result = compute_optimal_lineup(full_squad, current_starting_ids=set())
    assert result['captain']['id'] == 13  # 9.0 pts
    assert result['vice_captain']['id'] == 8  # 8.0 pts


def test_lineup_total_doubles_captain(full_squad):
    result = compute_optimal_lineup(full_squad, current_starting_ids=set())
    xi_sum = sum(p['predicted_pts'] for p in result['starting'])
    assert result['total_predicted'] == pytest.approx(
        round(xi_sum + result['captain']['predicted_pts'], 1))


def test_lineup_detects_promotions_and_benchings(full_squad):
    # Current XI wrongly starts the 1.0-pt DEF (id 7) over a better one
    current = {1, 3, 4, 5, 7, 8, 9, 10, 11, 13, 14}
    result = compute_optimal_lineup(full_squad, current_starting_ids=current)
    changes = {(c['type'], c['player']) for c in result['changes']}
    assert ('benched', 'P7') in changes
    starters = {p['id'] for p in result['starting']}
    assert 7 not in starters


# ---------------------------------------------------------------------------
# compute_chip_recommendations
# ---------------------------------------------------------------------------

def _fdr_matrix_with(gw_fixtures_by_team):
    """gw_fixtures_by_team: {team: {gw: [difficulties]}}"""
    teams = []
    all_gws = set()
    for team, gws in gw_fixtures_by_team.items():
        fixtures = []
        for gw, diffs in gws.items():
            all_gws.add(gw)
            for d in diffs:
                fixtures.append({'gameweek': gw, 'difficulty': d})
        teams.append({'short_name': team, 'fixtures': fixtures})
    return {'gameweeks': sorted(all_gws), 'teams': teams}


def test_bboost_recommends_the_dgw_gameweek():
    # GW31 is a DGW for both squad teams; GW30/32 are singles
    matrix = _fdr_matrix_with({
        'ARS': {30: [3], 31: [2, 3], 32: [3]},
        'LIV': {30: [3], 31: [2, 2], 32: [3]},
    })
    squad = [
        {'team': 'ARS', 'name': 'A', 'form': '5.0'},
        {'team': 'LIV', 'name': 'B', 'form': '6.0'},
    ]
    fixtures_map = {t['short_name']: t['fixtures'] for t in matrix['teams']}
    chips = [{'name': 'bboost', 'available': True}]
    recs = compute_chip_recommendations(chips, squad, matrix, fixtures_map)
    assert recs[0]['best_gw'] == 31
    assert recs[0]['confidence'] in ('high', 'medium', 'low')


def test_unavailable_chip_passes_through_unscored():
    matrix = _fdr_matrix_with({'ARS': {30: [3]}})
    chips = [{'name': 'bboost', 'available': False}]
    recs = compute_chip_recommendations(
        chips, [{'team': 'ARS', 'name': 'A', 'form': '5.0'}], matrix, {})
    assert 'best_gw' not in recs[0]


# ---------------------------------------------------------------------------
# detect_gw_scenario / build_player_pool
# ---------------------------------------------------------------------------

def test_detect_bgw_when_four_teams_blank():
    teams = [{'short_name': f'T{i}', 'fixtures': []} for i in range(4)]
    teams.append({'short_name': 'ARS', 'fixtures': [{'gameweek': 30}]})
    assert detect_gw_scenario({'teams': teams}, 30) == 'bgw'


def test_detect_dgw_when_six_teams_double():
    teams = [
        {'short_name': f'T{i}',
         'fixtures': [{'gameweek': 30}, {'gameweek': 30}]}
        for i in range(6)
    ]
    assert detect_gw_scenario({'teams': teams}, 30) == 'dgw'


def test_detect_standard_otherwise():
    teams = [{'short_name': 'ARS', 'fixtures': [{'gameweek': 30}]}]
    assert detect_gw_scenario({'teams': teams}, 30) == 'standard'


def test_player_pool_excludes_unavailable_and_low_chance(mock_bootstrap):
    teams_map = {t['id']: t for t in mock_bootstrap['teams']}
    pool = build_player_pool(mock_bootstrap, teams_map)
    names = {p['name'] for p in pool}
    assert 'InjuredPlayer' not in names          # status 'i'
    assert 'DoubtfulPlayer' in names             # status 'd', chance 25 >= 25
    assert 'Haaland' in names


# ---------------------------------------------------------------------------
# greedy_squad / optimise_chip_squad
# ---------------------------------------------------------------------------

def _pool_player(pid, etype, cost, ep, team='ARS'):
    return {'id': pid, 'name': f'P{pid}', 'team': team, 'element_type': etype,
            'now_cost': cost, 'ep_next': ep, 'form': ep,
            'chance_playing': None, 'news': '', 'price': cost,
            'points': 0, 'is_vice_captain': False}


@pytest.fixture
def big_pool():
    """Enough players in every position across many clubs."""
    pool = []
    pid = 1
    clubs = ['ARS', 'LIV', 'MCI', 'CHE', 'TOT', 'NEW', 'AVL', 'BHA']
    for etype, count in ((1, 6), (2, 12), (3, 12), (4, 8)):
        for i in range(count):
            club = clubs[pid % len(clubs)]
            ep = 6.0 - (i * 0.3)
            cost = 5.0 + (i % 4)
            pool.append(_pool_player(pid, etype, cost, ep, club))
            pid += 1
    return pool


def test_greedy_squad_respects_budget_and_club_limit(big_pool):
    result = greedy_squad(big_pool, 100.0, 4, 4, 2, lambda p: p['ep_next'],
                          bench_mode='freehit')
    assert result is not None
    squad = result['starters'] + result['bench']
    assert len(squad) == 15
    assert result['total_cost'] <= 100.0
    clubs = {}
    for p in squad:
        clubs[p['team']] = clubs.get(p['team'], 0) + 1
    assert max(clubs.values()) <= 3
    # Formation: 1 GK + 4 DEF + 4 MID + 2 FWD starters
    types = [p['element_type'] for p in result['starters']]
    assert types.count(1) == 1 and types.count(2) == 4
    assert types.count(3) == 4 and types.count(4) == 2


def test_greedy_squad_returns_none_when_budget_impossible(big_pool):
    assert greedy_squad(big_pool, 10.0, 4, 4, 2, lambda p: p['ep_next'],
                        bench_mode='freehit') is None


def test_optimise_chip_squad_flags_captain_and_formation(big_pool):
    result = optimise_chip_squad(
        big_pool, 100.0, lambda p: p['ep_next'], bench_mode='freehit',
        chip_name='freehit', target_gw=30)
    assert result is not None
    captains = [p for p in result['starters'] if p['is_captain']]
    assert len(captains) == 1
    assert captains[0]['ep_next'] == max(p['ep_next'] for p in result['starters'])
    assert result['formation'].count('-') == 2
    assert result['horizon_label'] == 'GW 30'


def test_optimise_wildcard_diff_partitions_squad(big_pool):
    current_ids = {1, 2, 3, 999}  # 999 not in optimal squad
    result = optimise_chip_squad(
        big_pool, 100.0, lambda p: p['ep_next'], bench_mode='wildcard',
        current_squad_ids=current_ids, chip_name='wildcard',
        next_5_gws=[30, 31, 32, 33, 34])
    assert result is not None
    diff = result['diff']
    keep_ids = {p['id'] for p in diff['keep']}
    bring_ids = {p['id'] for p in diff['bring_in']}
    assert keep_ids.isdisjoint(bring_ids)
    assert keep_ids <= current_ids
    all_ids = {p['id'] for p in result['starters'] + result['bench']}
    assert keep_ids | bring_ids == all_ids
