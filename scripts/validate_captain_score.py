"""
Wave 1b — captain_score validation helper.

Runs the CORR comparison between empirical_mean and adjusted_mean against
actual total_points using the shadow log accumulated since deploy. The
decision rule: flip CAPTAIN_SCORE_SHADOW_MODE in routes/captain.py to
False once r_adjusted > r_empirical consistently across 2-3 GWs.

Usage:
    python scripts/validate_captain_score.py
        Default: all seasons/GWs present in captain_score_log.

    python scripts/validate_captain_score.py --season 2026-27 --min-gw 1
        Limit to a specific season and gameweek range.

Output is a per-GW table + an overall summary, plus a recommendation line.
"""
import os
import sys
import argparse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from dotenv import load_dotenv
load_dotenv()

from services.db import execute as db_execute


def main():
    parser = argparse.ArgumentParser(description='Validate captain_score against actuals')
    parser.add_argument('--season', help='Filter to a specific season (e.g. 2025-26)')
    parser.add_argument('--min-gw', type=int, default=1, help='Lowest GW to include')
    parser.add_argument('--max-gw', type=int, default=38, help='Highest GW to include')
    args = parser.parse_args()

    where_clauses = ['csl.gameweek BETWEEN %s AND %s']
    params = [args.min_gw, args.max_gw]
    if args.season:
        where_clauses.append('csl.season = %s')
        params.append(args.season)
    where_sql = ' AND '.join(where_clauses)

    # Bridge captain_score_log.player_id (FPL element id) to
    # player_gameweek_stats.player_name (full name) via the players table.
    # players.code is the stable FPL code, NOT element id, so we use the
    # FPL bootstrap via Python instead of a SQL join.
    from scripts.fpl_api_client import FPLAPIClient
    bootstrap = FPLAPIClient().get_bootstrap_static() or {}
    id_to_fullname = {
        p['id']: f"{p.get('first_name', '')} {p.get('second_name', '')}".strip()
        for p in bootstrap.get('elements', [])
    }
    if not id_to_fullname:
        print('ERROR: bootstrap fetch returned no elements — cannot bridge log rows to actuals')
        sys.exit(1)

    log_rows = db_execute(
        f"""
        SELECT csl.season, csl.gameweek, csl.player_id,
               csl.empirical_mean::float AS empirical_mean,
               csl.adjusted_mean::float  AS adjusted_mean
        FROM captain_score_log csl
        WHERE {where_sql}
        """,
        tuple(params),
    )
    if not log_rows:
        print('No captain_score_log rows match the filter. Nothing to validate.')
        return

    # Get actual outcomes from player_gameweek_stats keyed by (season, gw, name).
    # Build a fresh param list so we don't accidentally append to `params`.
    actual_where = ['gameweek BETWEEN %s AND %s']
    actual_params = [args.min_gw, args.max_gw]
    if args.season:
        actual_where.append('season = %s')
        actual_params.append(args.season)
    actual_rows = db_execute(
        f"""
        SELECT season, gameweek, player_name, SUM(total_points)::float AS pts
        FROM player_gameweek_stats
        WHERE {' AND '.join(actual_where)}
        GROUP BY season, gameweek, player_name
        """,
        tuple(actual_params),
    )
    actual_by_key = {(r['season'], r['gameweek'], r['player_name']): r['pts'] for r in actual_rows}

    # Join in Python via bootstrap bridge
    pairs_by_gw: dict = {}
    unmatched_player_ids = 0
    unmatched_actuals = 0
    for r in log_rows:
        full = id_to_fullname.get(r['player_id'])
        if not full:
            unmatched_player_ids += 1
            continue
        actual = actual_by_key.get((r['season'], r['gameweek'], full))
        if actual is None:
            unmatched_actuals += 1
            continue
        key = (r['season'], r['gameweek'])
        pairs_by_gw.setdefault(key, []).append({
            'empirical': r['empirical_mean'],
            'adjusted': r['adjusted_mean'],
            'actual': actual,
        })

    if not pairs_by_gw:
        print('No (log, actual) pairs could be joined.')
        print(f'  Unmatched player_ids (no bootstrap entry): {unmatched_player_ids}')
        print(f'  Unmatched actuals    (no GW stats row):    {unmatched_actuals}')
        return

    print(f"{'season':<10} {'gw':>3}  {'n':>4}  {'r_empirical':>12}  {'r_adjusted':>11}  delta")
    print('-' * 60)

    all_emp: list = []
    all_adj: list = []
    all_act: list = []
    deltas: list = []

    for (season, gw), rows in sorted(pairs_by_gw.items()):
        if len(rows) < 3:
            continue
        emp = [r['empirical'] for r in rows]
        adj = [r['adjusted'] for r in rows]
        act = [r['actual'] for r in rows]
        r_emp = _pearson(emp, act)
        r_adj = _pearson(adj, act)
        delta = r_adj - r_emp
        deltas.append(delta)
        all_emp.extend(emp); all_adj.extend(adj); all_act.extend(act)
        print(f'{season:<10} {gw:>3}  {len(rows):>4}  '
              f'{r_emp:>+12.3f}  {r_adj:>+11.3f}  {delta:>+.3f}')

    if all_emp:
        overall_emp = _pearson(all_emp, all_act)
        overall_adj = _pearson(all_adj, all_act)
        print('-' * 60)
        print(f'{"OVERALL":<10} {"":>3}  {len(all_emp):>4}  '
              f'{overall_emp:>+12.3f}  {overall_adj:>+11.3f}  '
              f'{overall_adj - overall_emp:>+.3f}')
        print()
        if not deltas:
            verdict = 'INSUFFICIENT — need more per-GW data with ≥3 paired rows'
        elif sum(1 for d in deltas if d > 0) >= max(2, int(0.6 * len(deltas))):
            verdict = (
                f'FLIP recommended — adjusted beats empirical in '
                f'{sum(1 for d in deltas if d > 0)}/{len(deltas)} GWs. '
                f'Set CAPTAIN_SCORE_SHADOW_MODE = False in routes/captain.py.'
            )
        elif overall_adj > overall_emp:
            verdict = (
                'MIXED — overall adjusted beats empirical but per-GW signal is noisy. '
                'Wait for another GW or two before flipping.'
            )
        else:
            verdict = (
                'HOLD — adjusted does not yet beat empirical. Inspect signals_used '
                'distribution and consider tuning CAPTAIN_SCORE_CONFIG before flipping.'
            )
        print(f'Verdict: {verdict}')


def _pearson(xs: list, ys: list) -> float:
    """Pearson correlation between two equal-length lists. Returns 0 if undefined."""
    n = len(xs)
    if n < 2 or len(ys) != n:
        return 0.0
    mx = sum(xs) / n
    my = sum(ys) / n
    num = sum((xs[i] - mx) * (ys[i] - my) for i in range(n))
    den_x = (sum((xs[i] - mx) ** 2 for i in range(n))) ** 0.5
    den_y = (sum((ys[i] - my) ** 2 for i in range(n))) ** 0.5
    if den_x == 0 or den_y == 0:
        return 0.0
    return num / (den_x * den_y)


if __name__ == '__main__':
    main()
