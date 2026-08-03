"""
Wave 1b A.1 — backfill captain_score_log for historical GWs.

Calls CaptainScoreService.rank_candidates() against historical 2025-26
GWs so the validator (scripts/validate_captain_score.py) has real data
to compute CORR(adjusted, total_points) vs CORR(empirical, total_points)
without waiting for live 2026-27 traffic.

Pool selection: top-N MID + FWD by ownership_snapshots ownership at the
target GW. This approximates "candidates managers were actually
considering at the time" rather than current-form survivorship bias.

KNOWN LIMITATIONS (acknowledge in verdict interpretation):
  - Empirical distribution has a future-leak (always uses last 10 GWs of
    the season). Same leak applies to both empirical and adjusted, so the
    DELTA between them is still meaningful for measuring marginal signal
    contribution; absolute correlations are inflated.
  - In A.1, only the penalty_taker signal fires across most GWs:
      - press_conf has data for GW30 only
      - fixture signal is `deadline > NOW()`-gated, returns empty for
        historicals (fixed in A.2)
      - end_of_season is dormant when bootstrap.teams.played == 0

Usage:
    python scripts/backfill_captain_score_log.py
        Defaults: season=current (infer_season), GW10-38, pool=50.

    python scripts/backfill_captain_score_log.py --min-gw 30 --max-gw 38 --pool-size 30 --clear
        Restrict to season tail with smaller pool, clear prior log rows
        for the range first.
"""
import sys
import argparse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from dotenv import load_dotenv
load_dotenv()

from services.db import execute as db_execute, get_pool
from services.captain_score import get_captain_score_service
from scripts.fpl_api_client import FPLAPIClient
from scripts.utils.infer_season import infer_season


def get_candidate_pool(season: str, gw: int, pool_size: int, mid_fwd_ids: set) -> list:
    """
    Top-N MID+FWD by ownership at the target GW. Bridges via FPL bootstrap
    to keep the pool to attacking positions (captain candidates).
    """
    rows = db_execute(
        """
        WITH latest AS (
            SELECT DISTINCT ON (player_id) player_id, overall_ownership
            FROM ownership_snapshots
            WHERE season = %s AND gameweek = %s
            ORDER BY player_id, snapshot_at DESC
        )
        SELECT player_id FROM latest
        WHERE overall_ownership > 0
        ORDER BY overall_ownership DESC
        """,
        (season, gw),
    )
    return [r['player_id'] for r in rows if r['player_id'] in mid_fwd_ids][:pool_size]


def clear_log_range(season: str, min_gw: int, max_gw: int) -> int:
    pool = get_pool()
    conn = pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                'DELETE FROM captain_score_log WHERE season = %s AND gameweek BETWEEN %s AND %s',
                (season, min_gw, max_gw),
            )
            deleted = cur.rowcount
        conn.commit()
        return deleted
    finally:
        pool.putconn(conn)


def main():
    parser = argparse.ArgumentParser(description='Backfill captain_score_log for historical GWs')
    parser.add_argument('--season', default=infer_season(),
                        help='Season to backfill (default: current, e.g. 2026-27)')
    parser.add_argument('--min-gw', type=int, default=10,
                        help='Skip very early GWs where empirical sample is too thin')
    parser.add_argument('--max-gw', type=int, default=38)
    parser.add_argument('--pool-size', type=int, default=50,
                        help='Top-N MID+FWD by ownership at each GW')
    parser.add_argument('--clear', action='store_true',
                        help='DELETE existing rows for the season+GW range before backfilling')
    args = parser.parse_args()

    print(f'Season: {args.season}, GW range: {args.min_gw}-{args.max_gw}, pool: {args.pool_size}')

    bootstrap = FPLAPIClient().get_bootstrap_static() or {}
    mid_fwd_ids = {
        e['id'] for e in bootstrap.get('elements', [])
        if e.get('element_type') in (3, 4)
    }
    print(f'MID+FWD universe: {len(mid_fwd_ids)} players')

    if args.clear:
        deleted = clear_log_range(args.season, args.min_gw, args.max_gw)
        print(f'Cleared {deleted} existing log rows in range\n')

    svc = get_captain_score_service()
    total_scored = 0

    for gw in range(args.min_gw, args.max_gw + 1):
        pool = get_candidate_pool(args.season, gw, args.pool_size, mid_fwd_ids)
        if not pool:
            print(f'  GW{gw:>2}: no ownership data, skipping')
            continue

        ranked = svc.rank_candidates(pool, gw=gw, season=args.season)
        total_scored += len(ranked)

        # Show top 3 + signals summary
        with_signals = sum(1 for s in ranked if s.signals_used)
        sample = ', '.join(
            f"{s.player_name}({s.adjusted_mean:.1f})" for s in ranked[:3]
        )
        print(f'  GW{gw:>2}: scored {len(ranked):>2} from pool {len(pool):>2}, '
              f'{with_signals} with signals | top: {sample}')

    print(f'\nDone. {total_scored} total score rows written across '
          f'{args.max_gw - args.min_gw + 1} gameweeks.')
    print('Next: python scripts/validate_captain_score.py --season ' + args.season +
          f' --min-gw {args.min_gw} --max-gw {args.max_gw}')


if __name__ == '__main__':
    main()
