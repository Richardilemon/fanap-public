import pytest

from scripts import calibrate_report_card as C


def test_bands_split_at_target_shares():
    values = list(range(1000))                       # 0..999
    cut = C.cutoffs_from(values)
    assert [label for label, _ in cut] == ['Very lucky', 'Lucky', 'About fair', 'Unlucky']
    bands = dict(cut)
    share = lambda t: sum(v >= t for v in values) / len(values)
    assert share(bands['Very lucky']) == pytest.approx(0.10, abs=0.01)
    assert 1 - share(bands['Unlucky']) == pytest.approx(0.10, abs=0.01)


def test_cutoffs_from_empty_raises_value_error():
    with pytest.raises(ValueError, match="no values"):
        C.cutoffs_from([])


def _card(luck):
    return {'status': 'graded', 'summary': {'luck': 'x'}, 'result': {'luck_pts': luck}}


def test_grade_population_counts_failures_separately():
    from services.report_card_loader import FPLUnavailable, TeamNotFound

    def grade_one(team_id):
        if team_id == 1:
            raise TeamNotFound(team_id)
        if team_id == 2:
            raise FPLUnavailable(team_id)
        if team_id == 3:
            return {1: {'status': 'no_predictions'}}
        return {1: _card(0.5), 2: _card(1.0)}

    luck, counts = C.grade_population([1, 2, 3, 4, 5], grade_one)
    assert counts == {'graded': 2, 'not_found': 1, 'fpl_unavailable': 1, 'no_graded_gws': 1}
    assert luck == [0.5, 1.0, 0.5, 1.0]


def test_grade_population_skips_gameweeks_with_nothing_to_grade():
    ungradable = {'status': 'graded', 'summary': None, 'result': {'luck_pts': 0.0}}
    luck, counts = C.grade_population([7], lambda t: {2: _card(3.5), 3: ungradable})
    assert luck == [3.5] and counts['graded'] == 1


def test_share_at_or_above():
    assert C.share_at_or_above([1, 2, 3, 4], 3) == 0.5
    assert C.share_at_or_above([], 1) == 0.0


def test_format_summary_reports_bands_and_extremes():
    luck = [float(v) for v in range(-50, 50)]
    s = C.format_summary('2026-27', 1, {'graded': 10, 'not_found': 0, 'fpl_unavailable': 0,
                                        'no_graded_gws': 0}, luck, C.cutoffs_from(luck))
    assert 'Very lucky: +39.00' in s and 'Very unlucky: below' in s
    assert '11.0% Very lucky' in s and 'grading_version = 1' in s
    assert 'Skill' not in s and 'Decision' not in s
