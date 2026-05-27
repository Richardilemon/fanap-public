"""
Wave 0a — coverage audit on press_conference_signals.

Prints a per-(season, gameweek) coverage table and a per-source breakdown
so we can decide whether the Wave 0 backtests have enough ground truth.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv
load_dotenv()

from services.db import execute


def main():
    print("=" * 78)
    print("press_conference_signals — coverage audit")
    print("=" * 78)

    totals = execute("""
        SELECT COUNT(*)                          AS total_signals,
               COUNT(DISTINCT player_name)       AS distinct_players,
               COUNT(DISTINCT (season, gameweek)) AS distinct_gws,
               MIN(season || ' GW' || gameweek)  AS earliest,
               MAX(season || ' GW' || gameweek)  AS latest,
               MIN(created_at)                   AS first_signal_at,
               MAX(created_at)                   AS last_signal_at
        FROM press_conference_signals
    """)
    if not totals or not totals[0]['total_signals']:
        print("\nNo rows in press_conference_signals. Table exists but is empty.")
        print("Wave 0 backtests will need forward-only validation.")
        return

    t = totals[0]
    print(f"\nTotal signals      : {t['total_signals']}")
    print(f"Distinct players   : {t['distinct_players']}")
    print(f"Distinct GWs       : {t['distinct_gws']}")
    print(f"Earliest GW        : {t['earliest']}")
    print(f"Latest GW          : {t['latest']}")
    print(f"First created_at   : {t['first_signal_at']}")
    print(f"Last  created_at   : {t['last_signal_at']}")

    print("\n" + "-" * 78)
    print("Per-GW coverage")
    print("-" * 78)
    print(f"{'season':<10} {'gw':>3}  {'signals':>8}  {'players':>8}  {'sources'}")

    rows = execute("""
        SELECT season,
               gameweek,
               COUNT(*)                          AS signals,
               COUNT(DISTINCT player_name)       AS players,
               array_agg(DISTINCT source)        AS sources
        FROM press_conference_signals
        GROUP BY season, gameweek
        ORDER BY season, gameweek
    """)
    for r in rows:
        sources = ','.join(sorted(r['sources'] or []))
        print(f"{r['season']:<10} {r['gameweek']:>3}  "
              f"{r['signals']:>8}  {r['players']:>8}  {sources}")

    print("\n" + "-" * 78)
    print("Per-source totals")
    print("-" * 78)
    src_rows = execute("""
        SELECT source,
               COUNT(*)                          AS signals,
               COUNT(DISTINCT player_name)       AS players,
               COUNT(DISTINCT (season, gameweek)) AS gws,
               ROUND(AVG(confidence)::numeric, 2) AS avg_conf
        FROM press_conference_signals
        GROUP BY source
        ORDER BY signals DESC
    """)
    print(f"{'source':<20} {'signals':>8}  {'players':>8}  {'gws':>5}  {'avg_conf':>8}")
    for r in src_rows:
        print(f"{r['source']:<20} {r['signals']:>8}  {r['players']:>8}  "
              f"{r['gws']:>5}  {r['avg_conf']:>8}")

    print("\n" + "-" * 78)
    print("Signal-type mix")
    print("-" * 78)
    sig_rows = execute("""
        SELECT signal,
               COUNT(*)                          AS n,
               ROUND(AVG(confidence)::numeric, 2) AS avg_conf
        FROM press_conference_signals
        GROUP BY signal
        ORDER BY n DESC
    """)
    print(f"{'signal':<18} {'n':>6}  {'avg_conf':>8}")
    for r in sig_rows:
        print(f"{r['signal']:<18} {r['n']:>6}  {r['avg_conf']:>8}")

    print("\n" + "=" * 78)
    print("Backtest feasibility read")
    print("=" * 78)
    n_gws = t['distinct_gws']
    if n_gws >= 20:
        verdict = "STRONG — Wave 0b/0c backtests can proceed against a meaningful sample."
    elif n_gws >= 8:
        verdict = "MODERATE — backtests are informative but sample-size-bound. Note in writeup."
    elif n_gws >= 4:
        verdict = "WEAK — directional only. Consider RSS backfill before Wave 0b/0c."
    else:
        verdict = "INSUFFICIENT — fall back to forward-only validation through pre-season."
    print(f"\n{n_gws} GW(s) of coverage → {verdict}")


if __name__ == '__main__':
    main()
