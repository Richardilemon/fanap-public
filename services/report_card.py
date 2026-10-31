"""
Decision report card: pure grading math (spec §2, amended 2026-10-31). No DB,
no network.

Everything is measured against fanap's frozen pre-deadline prediction (xP),
discounted by the deadline chance of playing. Luck = what actually happened
minus what was expected. Decisions are not graded (docs/report_card_calibration.md):
instead, every call where the manager and fanap disagreed is scored by who the
actual points favoured ("You vs fanap").
"""
from typing import Dict, List, Optional

# Bump when the math or the bands change; cached cards are keyed by it.
# 1 = luck bands + You vs fanap (version 0 graded decisions with letters).
GRADING_VERSION = 1

# (label, minimum luck points), descending. Below the last -> 'Very unlucky'.
# From the 2026-10-30 calibration (298 random managers, GW2-8): about 10% of
# gameweeks land in each extreme. See docs/report_card_calibration.md.
LUCK_BANDS = [('Very lucky', 9.89), ('Lucky', 1.16), ('About fair', -3.81),
              ('Unlucky', -13.39)]

_NO_HIT_CHIPS = {'wildcard', 'freehit'}


def benchmark_xp(element: int, xp: Dict[int, float], chance: Dict[int, int]) -> Optional[float]:
    if element not in xp:
        return None
    pct = chance.get(element)
    return float(xp[element]) * (100 if pct is None else pct) / 100


def _r(v):
    return None if v is None else round(v, 2)


def _grade_captain(picks, chip, xp, chance, actual, minutes) -> Optional[dict]:
    xi = sorted((p for p in picks if p['position'] <= 11), key=lambda p: p['position'])
    cap = next((p for p in xi if p.get('is_captain')), None)
    if cap is None:
        return None
    cap_xp = benchmark_xp(cap['element'], xp, chance)
    if cap_xp is None:
        return None
    extra = 2 if chip == '3xc' else 1

    best_el, best_xp = cap['element'], cap_xp
    for p in xi:
        b = benchmark_xp(p['element'], xp, chance) or 0.0
        if b > best_xp:
            best_el, best_xp = p['element'], b

    vice = next((p for p in xi if p.get('is_vice_captain')), None)
    if minutes.get(cap['element'], 0) > 0:
        armband = cap['element']
    elif vice and minutes.get(vice['element'], 0) > 0:
        armband = vice['element']
    else:
        armband = None
    armband_actual = actual.get(armband, 0) if armband else 0

    return {
        'element': cap['element'], 'benchmark_xp': _r(cap_xp),
        'best_element': best_el, 'best_xp': _r(best_xp),
        'best_actual': actual.get(best_el, 0),
        'gap': _r(extra * (cap_xp - best_xp)),
        'armband_element': armband, 'armband_actual': armband_actual,
        'luck': _r(extra * (armband_actual - cap_xp)), 'extra': extra,
    }


def _grade_transfer(t, xp, chance, actual) -> dict:
    b_in = benchmark_xp(t['element_in'], xp, chance)
    b_out = benchmark_xp(t['element_out'], xp, chance)
    actual_diff = actual.get(t['element_in'], 0) - actual.get(t['element_out'], 0)
    graded = b_in is not None and b_out is not None
    process = b_in - b_out if graded else None
    return {
        'element_in': t['element_in'], 'element_out': t['element_out'],
        'graded': graded, 'process': _r(process),
        'luck': _r(actual_diff - process) if graded else None,
        'actual_diff': actual_diff,
        'actual_in': actual.get(t['element_in'], 0),
        'actual_out': actual.get(t['element_out'], 0),
    }


def grade_gameweek(picks: List[dict], transfers: List[dict], chip: Optional[str],
                   hit_cost: int, xp: Dict[int, float], chance: Dict[int, int],
                   actual: Dict[int, int], minutes: Dict[int, int]) -> dict:
    captain = _grade_captain(picks, chip, xp, chance, actual, minutes)
    graded = [_grade_transfer(t, xp, chance, actual) for t in transfers]
    hits = 0 if chip in _NO_HIT_CHIPS else int(hit_cost or 0)

    decisions = (captain['gap'] if captain else 0.0) - hits
    luck = captain['luck'] if captain else 0.0
    for t in graded:
        if t['graded']:
            decisions += t['process']
            luck += t['luck']

    return {
        'chip': chip, 'captain': captain, 'transfers': graded, 'hit_cost': hits,
        'decisions_xp': _r(decisions), 'luck_pts': _r(luck),
        'not_graded': sum(not t['graded'] for t in graded) + (captain is None),
    }


def luck_label(luck_pts: float, bands=LUCK_BANDS) -> str:
    for label, minimum in bands:
        if luck_pts >= minimum:
            return label
    return 'Very unlucky'


def _winner(you_pts: int, fanap_pts: int) -> str:
    return 'you' if you_pts > fanap_pts else 'fanap' if fanap_pts > you_pts else 'draw'


def head_to_head(result: dict) -> dict:
    """Calls where the manager and fanap disagreed, each won by actual points.
    Captain: you didn't captain fanap's top xP pick in your XI (if your captain
    blanked, the vice who took the armband stands in). Transfer: fanap's xP
    rated the player you sold above the one you bought."""
    calls = []
    c = result.get('captain')
    if c and c['element'] != c['best_element']:
        you = c['armband_element'] or c['element']
        calls.append({'kind': 'captain', 'you': you, 'fanap': c['best_element'],
                      'you_pts': c['armband_actual'], 'fanap_pts': c['best_actual'],
                      'winner': _winner(c['armband_actual'], c['best_actual'])})
    for t in result.get('transfers', []):
        if t['graded'] and t['process'] < 0:
            calls.append({'kind': 'transfer', 'you': t['element_in'], 'fanap': t['element_out'],
                          'you_pts': t['actual_in'], 'fanap_pts': t['actual_out'],
                          'winner': _winner(t['actual_in'], t['actual_out'])})
    tally = {w: sum(x['winner'] == w for x in calls) for w in ('you', 'fanap', 'draw')}
    return {'calls': calls, 'you': tally['you'], 'fanap': tally['fanap'], 'draws': tally['draw']}


def summarise(result: dict, bands=LUCK_BANDS) -> dict:
    return dict(head_to_head(result), luck=luck_label(result['luck_pts'], bands))
