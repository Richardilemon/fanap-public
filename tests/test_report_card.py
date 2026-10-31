import pytest

from services.report_card import (LUCK_BANDS, benchmark_xp, grade_gameweek,
                                  head_to_head, luck_label, summarise)


def picks(captain=1, vice=2, n=15):
    return [{'element': i, 'position': i, 'is_captain': i == captain,
             'is_vice_captain': i == vice, 'multiplier': 2 if i == captain else 1}
            for i in range(1, n + 1)]


XP = {1: 6.0, 2: 8.0, 3: 4.0, 12: 9.0}          # 12 is on the bench
PLAYED = {i: 90 for i in range(1, 16)}


def grade(**kw):
    args = dict(picks=picks(), transfers=[], chip=None, hit_cost=0, xp=XP,
                chance={}, actual={1: 2, 2: 10}, minutes=PLAYED)
    args.update(kw)
    return grade_gameweek(**args)


def test_benchmark_applies_chance_and_defaults_to_100():
    assert benchmark_xp(1, {1: 8.0}, {1: 75}) == pytest.approx(6.0)
    assert benchmark_xp(1, {1: 8.0}, {}) == pytest.approx(8.0)
    assert benchmark_xp(9, {1: 8.0}, {}) is None


def test_captain_not_best_bench_ignored():
    c = grade()['captain']
    assert c['best_element'] == 2 and c['best_xp'] == 8.0     # not bench 12
    assert c['best_actual'] == 10
    assert c['gap'] == pytest.approx(-2.0)
    assert c['luck'] == pytest.approx(2 - 6.0)


def test_captain_is_best():
    r = grade(picks=picks(captain=2, vice=1), actual={2: 10})
    assert r['captain']['gap'] == 0
    assert r['captain']['luck'] == pytest.approx(2.0)
    assert r['decisions_xp'] == 0


def test_doubtful_best_option_is_discounted():
    r = grade(chance={2: 50})                                 # 8.0 -> 4.0
    assert r['captain']['best_element'] == 1
    assert r['captain']['gap'] == 0


def test_vice_promotion():
    r = grade(minutes={**PLAYED, 1: 0})
    c = r['captain']
    assert c['element'] == 1 and c['gap'] == pytest.approx(-2.0)
    assert c['armband_element'] == 2 and c['armband_actual'] == 10
    assert c['luck'] == pytest.approx(10 - 6.0)


def test_neither_captain_nor_vice_played():
    c = grade(minutes={**PLAYED, 1: 0, 2: 0})['captain']
    assert c['armband_element'] is None and c['armband_actual'] == 0
    assert c['luck'] == pytest.approx(-6.0)


def test_triple_captain_doubles_extra():
    c = grade(chip='3xc')['captain']
    assert c['extra'] == 2
    assert c['gap'] == pytest.approx(-4.0)
    assert c['luck'] == pytest.approx(2 * (2 - 6.0))


def test_captain_without_prediction_not_graded():
    r = grade(picks=picks(captain=5, vice=2),
              transfers=[{'element_in': 2, 'element_out': 99}], xp={**XP, 99: 3.0})
    assert r['captain'] is None
    assert r['not_graded'] == 1
    assert r['decisions_xp'] == pytest.approx(5.0)            # transfer still graded


def test_transfer_process_luck_and_hits():
    r = grade(picks=picks(captain=2), actual={2: 10, 3: 1, 50: 7},
              transfers=[{'element_in': 3, 'element_out': 50}],
              xp={**XP, 50: 5.0}, hit_cost=4)
    t = r['transfers'][0]
    assert t['graded'] and t['process'] == pytest.approx(-1.0)
    assert t['actual_diff'] == -6
    assert t['luck'] == pytest.approx(-5.0)
    assert r['decisions_xp'] == pytest.approx(-1.0 - 4)
    assert r['luck_pts'] == pytest.approx(2.0 - 5.0)          # captain luck + transfer luck


@pytest.mark.parametrize('chip', ['wildcard', 'freehit'])
def test_wildcard_and_free_hit_have_no_hit_cost(chip):
    r = grade(picks=picks(captain=2), chip=chip, hit_cost=8,
              transfers=[{'element_in': 3, 'element_out': 50}], xp={**XP, 50: 5.0})
    assert r['hit_cost'] == 0
    assert r['decisions_xp'] == pytest.approx(-1.0)


def test_transfer_missing_prediction_not_graded():
    r = grade(picks=picks(captain=2), transfers=[{'element_in': 77, 'element_out': 3}])
    t = r['transfers'][0]
    assert not t['graded'] and t['process'] is None and t['luck'] is None
    assert r['not_graded'] == 1 and r['decisions_xp'] == 0


def test_no_transfers():
    r = grade(picks=picks(captain=2))
    assert r['transfers'] == [] and r['not_graded'] == 0


def test_double_and_blank_gameweek_use_totals():
    # DGW: xp and actual are already per-GW totals; blank: missing actual -> 0
    r = grade(picks=picks(captain=2), actual={2: 21},
              transfers=[{'element_in': 3, 'element_out': 50}], xp={**XP, 50: 5.0})
    assert r['captain']['luck'] == pytest.approx(21 - 8.0)
    assert r['transfers'][0]['actual_diff'] == 0


def test_luck_label_bands():
    bands = [('Very lucky', 10), ('Lucky', 1), ('About fair', -4), ('Unlucky', -13)]
    assert luck_label(10, bands) == 'Very lucky'
    assert luck_label(9.9, bands) == 'Lucky'
    assert luck_label(0, bands) == 'About fair'
    assert luck_label(-4.1, bands) == 'Unlucky'
    assert luck_label(-13.1, bands) == 'Very unlucky'


def test_calibrated_luck_bands_are_well_formed():
    values = [v for _, v in LUCK_BANDS]
    assert values == sorted(values, reverse=True)
    assert [l for l, _ in LUCK_BANDS] == ['Very lucky', 'Lucky', 'About fair', 'Unlucky']


def test_captain_agreeing_with_fanap_is_not_a_disagreement():
    h = head_to_head(grade(picks=picks(captain=2)))          # 2 has the best xP in the XI
    assert h == {'calls': [], 'you': 0, 'fanap': 0, 'draws': 0}


def test_captain_disagreement_won_by_actual_points():
    r = grade(actual={1: 12, 2: 10})                          # captain 1, fanap's pick 2
    h = head_to_head(r)
    assert h['calls'] == [{'kind': 'captain', 'you': 1, 'fanap': 2, 'you_pts': 12,
                           'fanap_pts': 10, 'winner': 'you'}]
    assert (h['you'], h['fanap'], h['draws']) == (1, 0, 0)
    assert head_to_head(grade(actual={1: 2, 2: 10}))['calls'][0]['winner'] == 'fanap'


def test_captain_blank_counts_the_vice_who_took_the_armband():
    r = grade(picks=picks(captain=1, vice=3), minutes={**PLAYED, 1: 0}, actual={1: 0, 2: 6, 3: 6})
    call = head_to_head(r)['calls'][0]
    assert (call['you'], call['you_pts'], call['winner']) == (3, 6, 'draw')


def test_transfer_disagreement_only_when_fanap_preferred_the_player_sold():
    xp = {**XP, 50: 5.0, 51: 1.0}
    r = grade(picks=picks(captain=2), xp=xp, actual={2: 10, 3: 9, 50: 2, 51: 0},
              transfers=[{'element_in': 3, 'element_out': 50},   # fanap: 4 < 5, disagreement
                         {'element_in': 3, 'element_out': 51},   # fanap agreed
                         {'element_in': 77, 'element_out': 50}]) # not graded
    h = head_to_head(r)
    assert h['calls'] == [{'kind': 'transfer', 'you': 3, 'fanap': 50, 'you_pts': 9,
                           'fanap_pts': 2, 'winner': 'you'}]


def test_summarise_has_luck_label_and_head_to_head():
    s = summarise(grade(actual={1: 12, 2: 10}))
    assert s['luck'] in {'Very lucky', 'Lucky', 'About fair', 'Unlucky', 'Very unlucky'}
    assert (s['you'], s['fanap']) == (1, 0) and len(s['calls']) == 1
