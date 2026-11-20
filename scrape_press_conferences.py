"""
Press Conference Signals Scraper
Fetches FPL news + BBC RSS + Guardian RSS, extracts availability signals via
Claude, and stores them in press_conference_signals for the next gameweek.

Designed to run as a cron job (Friday 07:00 UTC, 2h before prediction snapshot)
but supports manual runs and pre-season seeding via CLI flags.

Usage:
    python scrape_press_conferences.py
        - Auto-detect season and next unfinished GW. Default cron mode.

    python scrape_press_conferences.py --season 2026-27 --gameweek 1
        - Force a specific (season, gameweek). Useful for pre-season seeding
          or backfilling once 2026-27 fixtures are released.

    python scrape_press_conferences.py --dry-run
        - Print what would be stored without writing to DB.
"""
import sys
import os
import argparse
from pathlib import Path
from datetime import datetime

project_root = Path(__file__).parent
sys.path.insert(0, str(project_root))
sys.path.insert(0, str(project_root / 'scripts'))

from dotenv import load_dotenv
load_dotenv()

from scripts.fpl_api_client import FPLAPIClient
from scripts.utils.infer_season import infer_season
from services.press_conferences import get_press_conference_service, health_problem


def resolve_target(season_override: str = None, gameweek_override: int = None):
    """Return (season, gameweek, reason). gameweek is None if no run is warranted."""
    season = season_override or infer_season()

    if gameweek_override is not None:
        return season, gameweek_override, f"manual override --gameweek {gameweek_override}"

    client = FPLAPIClient()
    bootstrap = client.get_bootstrap_static()
    if not bootstrap:
        return season, None, "FPL bootstrap fetch failed"

    events = bootstrap.get('events', [])
    if not events:
        return season, None, "FPL bootstrap returned no events"

    for event in events:
        if not event.get('finished', False):
            return season, event['id'], f"auto-detected next unfinished GW{event['id']} ({event.get('deadline_time', '')})"

    return season, None, (
        f"all {len(events)} events finished — likely between seasons. "
        f"Last event id={events[-1]['id']}. Re-run after next-season fixtures "
        f"land in bootstrap, or pass --season/--gameweek to force."
    )


def main():
    parser = argparse.ArgumentParser(description="Scrape press conference availability signals")
    parser.add_argument("--season", help="Override season, e.g. '2026-27'")
    parser.add_argument("--gameweek", type=int, help="Override target gameweek")
    parser.add_argument("--dry-run", action="store_true", help="Print without DB writes")
    args = parser.parse_args()

    print("=" * 70)
    print("PRESS CONFERENCE SIGNALS")
    print("=" * 70)
    print(f"Date: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

    season, gameweek, reason = resolve_target(args.season, args.gameweek)
    print(f"Season: {season}")
    print(f"Resolution: {reason}")

    if gameweek is None:
        print("\nSKIP: no target gameweek. No signals will be stored this run.")
        print("This is not an error — exiting 0 so cron stays healthy.")
        sys.exit(0)

    print(f"Target gameweek: GW{gameweek}")

    service = get_press_conference_service()

    if args.dry_run:
        print("\nDRY RUN — would fetch from FPL news + BBC PL RSS + BBC team RSS + Guardian RSS")
        print("Skipping actual fetch and extraction.")
        sys.exit(0)

    print(f"Fetching availability signals...")
    total = service.run(gameweek, season)
    print(f"\nTotal signals stored: {total}")
    calls, failures = service.extraction_calls, service.extraction_failures
    print(f"Claude extraction calls: {calls} ({failures} failed)")

    problem = health_problem(total, calls, failures)
    if problem:
        # Exit non-zero so the workflow's job-alert opens a tracking issue.
        print(f"\nFAIL: {problem}")
        sys.exit(1)
    print("Press conference scrape complete!")


if __name__ == "__main__":
    main()
