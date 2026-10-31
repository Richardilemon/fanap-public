#!/usr/bin/env python3
"""
Calibrate the report card's luck bands (spec §7, amended 2026-10-31): grade
~300 random managers and set the bands so ~10% of gameweeks land at each
extreme. Prints a markdown summary for docs/report_card_calibration.md.

The decisions grade and its top-vs-random skill check were dropped after they
failed three times (see docs/report_card_calibration.md); this script no
longer runs them.

    python scripts/calibrate_report_card.py --season 2026-27 --random 300
"""
import argparse
import os
import random
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Share of gameweeks at or above each band's minimum.
TARGETS = [('Very lucky', 0.10), ('Lucky', 0.35), ('About fair', 0.65), ('Unlucky', 0.90)]
MAX_UNAVAILABLE = 0.10


def cutoffs_from(values):
    if not values:
        raise ValueError("no values")
    s = sorted(values, reverse=True)
    return [(label, round(s[min(len(s) - 1, int(share * len(s)))], 2))
            for label, share in TARGETS]


def grade_population(ids, grade_one):
    """Luck per graded gameweek across a population, with failure counts."""
    from services.report_card_loader import FPLUnavailable, TeamNotFound

    luck = []
    counts = {'graded': 0, 'not_found': 0, 'fpl_unavailable': 0, 'no_graded_gws': 0}
    for team_id in ids:
        try:
            cards = grade_one(team_id)
        except TeamNotFound:
            counts['not_found'] += 1
            continue
        except FPLUnavailable:
            counts['fpl_unavailable'] += 1
            continue
        # summary=None marks "Not enough to grade": luck is 0 by construction there.
        graded = [c['result'] for c in cards.values()
                  if c.get('status') == 'graded' and c.get('summary', {}) is not None]
        if not graded:
            counts['no_graded_gws'] += 1
            continue
        counts['graded'] += 1
        luck += [r['luck_pts'] for r in graded]
    return luck, counts


def share_at_or_above(values, cutoff):
    if not values:
        return 0.0
    return sum(v >= cutoff for v in values) / len(values)


def format_summary(season, version, counts, luck, cutoffs):
    bands = dict(cutoffs)
    very_lucky = share_at_or_above(luck, bands['Very lucky'])
    very_unlucky = 1 - share_at_or_above(luck, bands['Unlucky'])
    return f"""# Report card calibration (grading_version = {version})

Season {season}. Random managers graded: {counts['graded']}; gameweeks: {len(luck)}.
{counts['not_found']} not found, {counts['fpl_unavailable']} FPL unavailable, {counts['no_graded_gws']} with no graded gameweeks.

## Luck bands (minimum points vs expected)
{chr(10).join(f'- {label}: {value:+.2f}' for label, value in cutoffs)}
- Very unlucky: below {bands['Unlucky']:+.2f}

## Realised shares
- {very_lucky:.1%} Very lucky, {very_unlucky:.1%} Very unlucky
- mean luck per GW: {statistics.fmean(luck):+.2f}"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--season', required=True)
    ap.add_argument('--random', type=int, default=300)
    ap.add_argument('--seed', type=int, default=2026)
    args = ap.parse_args()

    from dotenv import load_dotenv
    load_dotenv('.env')
    from scripts.fpl_api_client import FPLAPIClient
    from services.report_card import GRADING_VERSION
    from services.report_card_loader import get_season_cards

    client = FPLAPIClient()
    boot = client.get_bootstrap_static()
    rng = random.Random(args.seed)
    total = int(boot.get('total_players') or 10_000_000)
    ids = [rng.randint(1, total) for _ in range(args.random)]

    luck, counts = grade_population(ids, lambda t: get_season_cards(t, args.season, boot, client))
    if counts['fpl_unavailable'] > MAX_UNAVAILABLE * len(ids):
        sys.exit(f"ERROR: {counts['fpl_unavailable']}/{len(ids)} FPL unavailable; aborting. {counts}")
    if not luck:
        sys.exit(f"ERROR: no graded gameweeks; cannot set bands. {counts}")
    print(format_summary(args.season, GRADING_VERSION, counts, luck, cutoffs_from(luck)))


if __name__ == '__main__':
    main()
