#!/usr/bin/env python3
"""
Evidence behind D6 (docs/model_decisions.md). Read-only.

Rebuilds xg_minutes_v1 and xg_minutes_v2 for already-scored gameweeks using
only matches before each deadline, and prints:
  1. rebuilt v1 vs the v1 predictions actually saved before those deadlines
     (shows the rebuild is faithful);
  2. v2's error if its predictions were scaled by a constant k, which is why D6
     has no bias correction.

Rebuilt predictions are xg_minutes_v2_reconstructed: evidence only, never part
of a promotion (decision log rule 4).

    python scripts/check_xg_v2_rebuild.py --season 2026-27 --gws 10-14
"""
import argparse
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services import xp_models as m  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--season', required=True)
    ap.add_argument('--gws', required=True, help='e.g. 10-14')
    args = ap.parse_args()
    lo, hi = (int(x) for x in args.gws.split('-'))
    gws = list(range(lo, hi + 1))

    from dotenv import load_dotenv
    load_dotenv('.env')
    from services.db import execute
    from intel.gw_tracking import fetch_summaries, parse_deadline
    from scripts.fpl_api_client import FPLAPIClient

    client = FPLAPIClient()
    bootstrap = client.get_bootstrap_static()
    fixtures = client.get_fixtures()
    elements = bootstrap['elements']
    print(f'Fetching element-summary for {len(elements)} players...', flush=True)
    summaries = fetch_summaries(client, elements)
    histories = {pid: s.get('history', []) for pid, s in summaries.items()}
    past = {pid: s.get('history_past', []) for pid, s in summaries.items()}
    positions = {e['id']: e['element_type'] for e in elements}
    teams = {e['id']: e['team'] for e in elements}
    prior = m.previous_season_name(args.season)
    deadlines = {e['id']: parse_deadline(e['deadline_time']) for e in bootstrap['events']}

    q = ("SELECT gameweek, player_id, {cols} FROM {table} "
         "WHERE season = %s AND prediction_method = %s AND gameweek = ANY(%s)")
    saved = {(r['gameweek'], r['player_id']): r for r in execute(
        q.format(cols='predicted_points, chance_of_playing', table='prediction_snapshots'),
        (args.season, m.XG_MINUTES_V1, gws))}
    actual = {(r['gameweek'], r['player_id']): r for r in execute(
        q.format(cols='actual_points, minutes', table='model_scores'),
        (args.season, m.XG_MINUTES_V1, gws))}

    diffs, played = [], []   # played: (v1, v2) compared prediction, actual
    for gw in gws:
        v1 = m.xg_minutes_v1(histories, positions, teams, fixtures, gw, deadlines[gw])
        v2 = m.xg_minutes_v2(histories, past, positions, teams, fixtures, gw, deadlines[gw],
                             prior_season=prior)
        for key, s in saved.items():
            if key[0] != gw or key[1] not in v1:
                continue
            diffs.append(abs(v1[key[1]] - float(s['predicted_points'])))
            a = actual.get(key)
            if a and a['minutes'] > 0 and key[1] in v2:
                chance = s['chance_of_playing']
                played.append((m.benchmark(m.XG_MINUTES_V1, v1[key[1]], chance),
                               m.benchmark(m.XG_MINUTES_V2, v2[key[1]], chance),
                               a['actual_points']))

    acts = [a for *_, a in played]
    print(f'\n1. Rebuilt v1 vs saved v1, {len(diffs)} rows: mean abs diff '
          f'{statistics.fmean(diffs):.4f}, max {max(diffs):.4f}')
    print(f'\n2. {len(played)} played player-GWs; actual points mean {statistics.fmean(acts):.2f}, '
          f'median {statistics.median(acts):.1f}')
    print(f'   v1 MAE {statistics.fmean(abs(v1 - a) for v1, _, a in played):.3f}')
    k_mean = sum(acts) / sum(v2 for _, v2, _ in played)
    for k in (0.8, 0.9, 1.0, 1.1, 1.2, round(k_mean, 3)):
        mae = statistics.fmean(abs(k * v2 - a) for _, v2, a in played)
        bias = statistics.fmean(k * v2 - a for _, v2, a in played)
        note = '  <- zero bias' if k == round(k_mean, 3) else ''
        print(f'   v2 x {k:<5} MAE {mae:.3f}  bias {bias:+.2f}{note}')


if __name__ == '__main__':
    main()
