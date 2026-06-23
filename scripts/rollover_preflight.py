#!/usr/bin/env python3
"""
Season-rollover preflight check (read-only).

Run before flipping the read side to a new season (see docs/season_rollover.md).
It tells you whether the new season's data is loaded, so you don't set
FPL_SEASON to a season the DB can't serve yet (which would show empty pages).

Usage:
    python scripts/rollover_preflight.py            # checks infer_season()'s season
    python scripts/rollover_preflight.py 2026-27    # checks a specific target season

Read-only: it never writes. Exit code 0 = READY, 1 = NOT READY (or error).
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv

load_dotenv()

from scripts.fpl_api_client import FPLAPIClient
from scripts.utils.infer_season import infer_season
from services.db import execute
from services.season import get_current_season, is_offseason, resolve_current_gameweek

# Season-scoped tables we expect to be populated before the read side flips.
SEASON_TABLES = ('game_weeks', 'teams', 'fixtures', 'player_gameweek_stats')


def _counts(table: str) -> dict:
    """{season: row_count} for a season-scoped table (read-only)."""
    try:
        rows = execute(f"SELECT season, COUNT(*) AS n FROM {table} GROUP BY season ORDER BY season")
        return {r['season']: r['n'] for r in rows}
    except Exception as e:
        return {'__error__': str(e)}


def main() -> int:
    target = (sys.argv[1].strip() if len(sys.argv) > 1 else infer_season())

    print("=" * 64)
    print("  FPL SEASON ROLLOVER — PREFLIGHT (read-only)")
    print("=" * 64)

    # 1. Season resolution alignment
    fpl_season_env = os.getenv('FPL_SEASON') or '(unset)'
    print("\nSeason resolution:")
    print(f"  target season (checking) : {target}")
    print(f"  infer_season() (calendar): {infer_season()}")
    print(f"  FPL_SEASON env override  : {fpl_season_env}")
    print(f"  get_current_season()     : {get_current_season()}")

    # 2. Live-gameweek / offseason reading from the bootstrap
    try:
        bootstrap = FPLAPIClient().get_bootstrap_static() or {}
    except Exception as e:
        bootstrap = {}
        print(f"\n⚠️  Could not fetch bootstrap-static: {e}")
    gw, is_live = resolve_current_gameweek(bootstrap)
    print("\nBootstrap state:")
    print(f"  resolve_current_gameweek : gw={gw}, is_live={is_live}")
    print(f"  is_offseason             : {is_offseason(bootstrap)}")

    # 3. Per-season row counts for the season-scoped tables
    print("\nDB rows by season:")
    target_ready = True
    for table in SEASON_TABLES:
        counts = _counts(table)
        if '__error__' in counts:
            print(f"  {table:24} ERROR: {counts['__error__']}")
            target_ready = False
            continue
        summary = ", ".join(f"{s}={n}" for s, n in counts.items()) or "(empty)"
        have = counts.get(target, 0)
        flag = "✅" if have else "❌"
        print(f"  {flag} {table:24} {summary}")
        if not have:
            target_ready = False

    # 4. Verdict
    print("\n" + "=" * 64)
    if target_ready:
        print(f"  ✅ READY — '{target}' data is loaded. Safe to set FPL_SEASON={target}.")
    else:
        print(f"  ❌ NOT READY — '{target}' is missing rows above.")
        print("     Load the new season first (see docs/season_rollover.md step 3),")
        print("     then re-run this check before flipping FPL_SEASON.")
    print("=" * 64)
    return 0 if target_ready else 1


if __name__ == '__main__':
    sys.exit(main())
