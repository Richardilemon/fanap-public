#!/usr/bin/env python3
"""
Champion vs challengers (docs/model_decisions.md D3). Reads model_scores and
prints the scoreboard plus each challenger's promotion verdict, for pasting
into the decision log.

    python scripts/compare_models.py --season 2026-27
"""
import argparse
import math
import os
import statistics
import sys
from typing import Dict, List

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.xp_models import CHAMPION, FPL_EP_NEXT, XG_MINUTES_V1, XG_MINUTES_V2  # noqa: E402

# D3, fixed before any challenger GW was scored.
RULE = {'first_gw': 10, 'window': 6, 'last_gw': 17, 'p': 0.05, 'min_gw_wins': 4,
        'top_k': 1, 'captain_tolerance': 1.0}
# D6 (xg_minutes_v2), fixed before its first GW: top 5 picks instead of the top one.
RULE_D6 = {'first_gw': 16, 'window': 6, 'last_gw': 23, 'p': 0.05, 'min_gw_wins': 4,
           'top_k': 5, 'captain_tolerance': 0.5}
PROMOTABLE = {XG_MINUTES_V1, XG_MINUTES_V2}


def _index(rows: List[dict]) -> Dict[tuple, dict]:
    return {(r['gameweek'], r['player_id'], r['prediction_method']): r for r in rows}


def paired(rows: List[dict], gw: int, a: str, b: str) -> List[tuple]:
    """(abs error a, abs error b) for players who played and have both predictions."""
    idx = _index(rows)
    out = []
    for (g, pid, method), r in idx.items():
        if g != gw or method != a or r['minutes'] <= 0:
            continue
        o = idx.get((gw, pid, b))
        if o is not None:
            out.append((abs(float(r['benchmark']) - r['actual_points']),
                        abs(float(o['benchmark']) - o['actual_points'])))
    return out


def top_pick_points(rows: List[dict], gw: int, method: str, k: int = 1):
    """Mean actual points of the method's k highest-predicted players."""
    mine = [r for r in rows if r['gameweek'] == gw and r['prediction_method'] == method]
    if not mine:
        return None
    top = sorted(mine, key=lambda r: float(r['benchmark']), reverse=True)[:k]
    return statistics.fmean(r['actual_points'] for r in top)


def evaluate(rows: List[dict], challenger: str, champion: str = CHAMPION, rule=RULE) -> dict:
    gws_all = sorted({r['gameweek'] for r in rows})
    both = [g for g in gws_all if rule['first_gw'] <= g <= rule['last_gw']
            and paired(rows, g, champion, challenger)]
    window = both[:rule['window']]
    per_gw, diffs, wins, cap, top1 = [], [], 0, [], []
    for g in window:
        pairs = paired(rows, g, champion, challenger)
        mae_c = statistics.fmean(p[0] for p in pairs)
        mae_x = statistics.fmean(p[1] for p in pairs)
        wins += mae_x < mae_c
        diffs += [p[0] - p[1] for p in pairs]  # > 0: challenger closer
        k = rule['top_k']
        cap.append(top_pick_points(rows, g, challenger, k) - top_pick_points(rows, g, champion, k))
        top1.append(top_pick_points(rows, g, challenger) - top_pick_points(rows, g, champion))
        per_gw.append({'gw': g, 'n': len(pairs), 'champion': mae_c, 'challenger': mae_x})

    out = {'challenger': challenger, 'gws': window, 'per_gw': per_gw, 'gw_wins': wins,
           'z': None, 'p': None, 'captain_diff': statistics.fmean(cap) if cap else None,
           'top1_diff': statistics.fmean(top1) if top1 else None, 'top_k': rule['top_k'],
           'promotable': challenger in PROMOTABLE}
    if len(window) < rule['window']:
        latest = max(gws_all) if gws_all else 0
        out['verdict'] = 'FAIL (window not filled by GW%d)' % rule['last_gw'] \
            if latest >= rule['last_gw'] else 'PENDING (%d/%d GWs)' % (len(window), rule['window'])
        return out
    sd = statistics.stdev(diffs) if len(diffs) > 1 else 0.0
    mean = statistics.fmean(diffs)
    if sd > 0:
        out['z'] = mean / (sd / math.sqrt(len(diffs)))
        out['p'] = 1 - statistics.NormalDist().cdf(out['z'])
    else:  # every pair differs by the same amount: certain either way
        out['p'] = 0.0 if mean > 0 else 1.0
    passed = (out['p'] is not None and out['p'] < rule['p']
              and wins >= rule['min_gw_wins']
              and out['captain_diff'] >= -rule['captain_tolerance'])
    out['verdict'] = 'PASS' if passed else 'FAIL'
    return out


def format_report(season: str, results: List[dict]) -> str:
    lines = [f'# Model comparison, {season} (rules: docs/model_decisions.md D3, D6)', '']
    for r in results:
        tag = '' if r['promotable'] else ' (benchmark only, not promotable)'
        rule = 'D6' if r['challenger'] == XG_MINUTES_V2 else 'D3'
        lines.append(f"## {r['challenger']} vs {CHAMPION}{tag} (rule {rule})")
        lines.append('| GW | n played | champion MAE | challenger MAE |')
        lines.append('|---|---|---|---|')
        for g in r['per_gw']:
            lines.append(f"| {g['gw']} | {g['n']} | {g['champion']:.2f} | {g['challenger']:.2f} |")
        p = 'n/a' if r['p'] is None else f"{r['p']:.4f}"
        cap = 'n/a' if r['captain_diff'] is None else f"{r['captain_diff']:+.2f}"
        label = 'captain pick' if r['top_k'] == 1 else f"top {r['top_k']} picks"
        line = (f"- GWs with lower MAE: {r['gw_wins']}/{len(r['gws'])}; paired p = {p}; "
                f"{label} vs champion: {cap} pts/GW")
        if r['top_k'] != 1 and r['top1_diff'] is not None:
            line += f" (top pick, not binding: {r['top1_diff']:+.2f})"
        lines.append(line)
        lines.append(f"- **{r['verdict']}**" if r['promotable'] else f"- result: {r['verdict']}")
        lines.append('')
    return '\n'.join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--season', required=True)
    args = ap.parse_args()
    from dotenv import load_dotenv
    load_dotenv('.env')
    from services.db import execute
    rows = execute(
        "SELECT gameweek, player_id, prediction_method, benchmark, actual_points, minutes "
        "FROM model_scores WHERE season = %s", (args.season,))
    print(format_report(args.season, [evaluate(rows, XG_MINUTES_V1),
                                      evaluate(rows, XG_MINUTES_V2, rule=RULE_D6),
                                      evaluate(rows, FPL_EP_NEXT)]))


if __name__ == '__main__':
    main()
