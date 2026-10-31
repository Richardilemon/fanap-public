#!/usr/bin/env python3
"""
Rebuild pre-deadline predictions for GWs that were never captured live (spec §5).

Validates first: rebuilds a GW that *was* captured live (default GW8) using
the multipliers inferred from those live rows, and compares. Only if the gate
passes (r >= 0.98, mean abs diff <= 0.15, top-20 overlap >= 18) does --write
store GW2-7 as prediction_method = 'ppg_x_fdr_reconstructed'. Those rows feed
the report card only, never the public Track Record.

    python scripts/reconstruct_predictions.py --season 2026-27 --validate-gw 8 --gws 2-7
    python scripts/reconstruct_predictions.py --season 2026-27 --validate-gw 8 --gws 2-7 --write
"""
import argparse
import os
import statistics
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.prediction_feedback import (FDR_DEFAULTS, POSITIONS_MAP,  # noqa: E402
                                          PRICE_TIER_DEFAULTS, _fdr_bracket,
                                          _price_tier, snapshot_xp)

METHOD = 'ppg_x_fdr_reconstructed'
GATE = {'r': 0.98, 'mad': 0.15, 'top20': 18, 'coverage': 0.02}


def _ko(s):
    return datetime.strptime(s, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)


def form_as_of(history, deadline):
    start = deadline - timedelta(days=30)
    pts = [h['total_points'] for h in history
           if h.get('kickoff_time') and start <= _ko(h['kickoff_time']) < deadline]
    return round(sum(pts) / len(pts), 1) if pts else 0.0


def gw_inputs(history, gw, fixtures_by_id):
    rows = [h for h in history if h.get('round') == gw]
    if not rows:
        return None
    fdrs = []
    for h in rows:
        f = fixtures_by_id.get(h['fixture'])
        if f:
            fdrs.append(f['team_h_difficulty'] if h['was_home'] else f['team_a_difficulty'])
    return (rows[0]['value'] / 10.0, fdrs) if fdrs else None


def rebuild_gw(histories, elements, gw, deadline, fixtures_by_id, fdr_mult, price_mult):
    out = {}
    for pid, hist in histories.items():
        inputs = gw_inputs(hist, gw, fixtures_by_id)
        if not inputs:
            continue
        price, fdrs = inputs
        xp = snapshot_xp(form_as_of(hist, deadline), price, fdrs, fdr_mult, price_mult)
        if xp is not None:
            out[pid] = round(xp, 2)
    return out


def infer_multipliers(live_rows):
    """Recover the multipliers a live snapshot used: FDR from the stored
    fdr_multiplier, price tier from predicted / (form x fdr) on single-fixture
    rows. Brackets/tiers with no rows fall back to the defaults."""
    fdr_by, tier_by = {}, {}
    for r in live_rows:
        fdr_by.setdefault(_fdr_bracket(int(r['next_fixture_fdr'])), []).append(float(r['fdr_multiplier']))
        if not r['is_dgw'] and float(r['form_value']) > 0:
            tier_by.setdefault(_price_tier(float(r['price'])), []).append(
                float(r['predicted_points']) / (float(r['form_value']) * float(r['fdr_multiplier'])))
    fdr = {b: statistics.median(v) for b, v in fdr_by.items()}
    tier = {t: statistics.median(v) for t, v in tier_by.items()}
    return (lambda f: fdr.get(_fdr_bracket(f), FDR_DEFAULTS[_fdr_bracket(f)]['default']),
            lambda p: tier.get(_price_tier(p), PRICE_TIER_DEFAULTS[_price_tier(p)]['default']))


def compare(rebuilt, live):
    common = sorted(set(rebuilt) & set(live))
    a, b = [rebuilt[i] for i in common], [live[i] for i in common]
    r = statistics.correlation(a, b) if len(common) > 2 else 0.0
    mad = statistics.fmean(abs(x - y) for x, y in zip(a, b)) if common else float('inf')
    top = lambda d: set(sorted(d, key=d.get, reverse=True)[:20])
    overlap = len(top(rebuilt) & top(live))
    only_live, only_rebuilt = len(set(live) - set(rebuilt)), len(set(rebuilt) - set(live))
    covered = (only_live + only_rebuilt) <= GATE['coverage'] * len(live)
    return {'r': r, 'mad': mad, 'top20_overlap': overlap, 'n': len(common),
            'only_live': only_live, 'only_rebuilt': only_rebuilt,
            'passed': (r >= GATE['r'] and mad <= GATE['mad'] and overlap >= GATE['top20']
                       and covered)}


def _gws(spec):
    lo, _, hi = spec.partition('-')
    return list(range(int(lo), int(hi or lo) + 1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--season', required=True)
    ap.add_argument('--validate-gw', type=int, default=8)
    ap.add_argument('--gws', default='2-7')
    ap.add_argument('--write', action='store_true')
    args = ap.parse_args()

    from dotenv import load_dotenv
    load_dotenv()
    import psycopg2.extras
    from scripts.fpl_api_client import FPLAPIClient
    from services.db import execute, get_pool

    client = FPLAPIClient()
    boot = client.get_bootstrap_static()
    fixtures_by_id = {f['id']: f for f in client.get_fixtures() or []}
    dls = {e['id']: _ko(e['deadline_time']) for e in boot['events']}
    elements = {e['id']: e for e in boot['elements']}

    print(f'Fetching {len(elements)} player histories (one-time, ~0.5s each)...')
    histories = {}
    for i, pid in enumerate(elements, 1):
        summary = client.get_player_summary(pid)
        if summary is None:
            sys.exit(f'element-summary/{pid} failed; aborting with nothing written')
        histories[pid] = summary.get('history', [])
        if i % 100 == 0:
            print(f'  {i}/{len(elements)}')

    live_rows = execute(
        "SELECT player_id, predicted_points, form_value, price, next_fixture_fdr, "
        "fdr_multiplier, is_dgw FROM prediction_snapshots "
        "WHERE season = %s AND gameweek = %s AND prediction_method = 'ppg_x_fdr'",
        (args.season, args.validate_gw))
    if not live_rows:
        sys.exit(f'No live snapshot for GW{args.validate_gw}; cannot validate')
    fdr_m, price_m = infer_multipliers(live_rows)
    rebuilt = rebuild_gw(histories, elements, args.validate_gw, dls[args.validate_gw],
                         fixtures_by_id, fdr_m, price_m)
    res = compare(rebuilt, {r['player_id']: float(r['predicted_points']) for r in live_rows})
    print(f"GW{args.validate_gw} gate: r={res['r']:.4f} mad={res['mad']:.3f} "
          f"top20={res['top20_overlap']} n={res['n']} only_live={res['only_live']} "
          f"only_rebuilt={res['only_rebuilt']} -> {'PASS' if res['passed'] else 'FAIL'}")
    live_form = {r['player_id']: float(r['form_value']) for r in live_rows}
    diffs = [abs(form_as_of(histories[pid], dls[args.validate_gw]) - f)
             for pid, f in live_form.items() if pid in histories]
    if diffs:
        print(f"GW{args.validate_gw} form check (diagnostic, not gated): "
              f"mean abs diff={statistics.fmean(diffs):.3f} "
              f"players differing by >0.05: {sum(1 for d in diffs if d > 0.05)}/{len(diffs)}")
    if not res['passed']:
        sys.exit('Gate failed: nothing written. Fallback: launch the report card from GW8.')

    # GW2-7 used the multipliers in force then. Unless the season had
    # recalibrated rows before GW8 (checked in Step 6), that is the defaults.
    default_fdr = lambda f: FDR_DEFAULTS[_fdr_bracket(f)]['default']
    default_price = lambda p: PRICE_TIER_DEFAULTS[_price_tier(p)]['default']
    out = []
    for gw in _gws(args.gws):
        n_fix = sum(1 for f in fixtures_by_id.values() if f.get('event') == gw)
        preds = rebuild_gw(histories, elements, gw, dls[gw], fixtures_by_id,
                           default_fdr, default_price)
        print(f'GW{gw}: {len(preds)} players, {n_fix} fixtures currently in this GW')
        for pid, xp in preds.items():
            e = elements[pid]
            price, fdrs = gw_inputs(histories[pid], gw, fixtures_by_id)
            out.append((args.season, gw, pid, e.get('web_name', ''),
                        POSITIONS_MAP.get(e.get('element_type'), '???'), xp,
                        form_as_of(histories[pid], dls[gw]), price, fdrs[0],
                        default_fdr(fdrs[0]), len(fdrs) > 1, METHOD, None))

    if not args.write:
        print(f'Dry run: {len(out)} rows would be written. Re-run with --write.')
        return
    pool = get_pool()
    conn = pool.getconn()
    try:
        with conn.cursor() as cur:
            psycopg2.extras.execute_values(cur, """
                INSERT INTO prediction_snapshots
                  (season, gameweek, player_id, player_name, position, predicted_points,
                   form_value, price, next_fixture_fdr, fdr_multiplier, is_dgw,
                   prediction_method, chance_of_playing)
                VALUES %s
                ON CONFLICT (season, gameweek, player_id, prediction_method) DO UPDATE SET
                  predicted_points = EXCLUDED.predicted_points, form_value = EXCLUDED.form_value,
                  price = EXCLUDED.price, next_fixture_fdr = EXCLUDED.next_fixture_fdr,
                  fdr_multiplier = EXCLUDED.fdr_multiplier, is_dgw = EXCLUDED.is_dgw,
                  created_at = NOW()
            """, out)
        conn.commit()
        print(f'Wrote {len(out)} reconstructed rows.')
    finally:
        pool.putconn(conn)


if __name__ == '__main__':
    main()
