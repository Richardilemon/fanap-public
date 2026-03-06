"""
Press Conference Signals Scraper
Fetches FPL news + BBC RSS, extracts availability signals via Claude,
and stores them in press_conference_signals for the next gameweek.
Designed to run as a cron job (Friday 07:00 UTC, 2h before prediction snapshot).
"""
import sys
import os
from pathlib import Path

# Add project root and scripts to path
project_root = Path(__file__).parent
sys.path.insert(0, str(project_root))
sys.path.insert(0, str(project_root / 'scripts'))

from dotenv import load_dotenv
load_dotenv()

from datetime import datetime
from scripts.fpl_api_client import FPLAPIClient
from scripts.utils.infer_season import infer_season
from services.press_conferences import get_press_conference_service

print("=" * 70)
print("PRESS CONFERENCE SIGNALS")
print("=" * 70)
print(f"Date: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

season = infer_season()
print(f"Season: {season}")

# Determine next unfinished gameweek
client = FPLAPIClient()
bootstrap = client.get_bootstrap_static()

if not bootstrap:
    print("Failed to fetch bootstrap data")
    sys.exit(1)

next_gw = None
for event in bootstrap.get('events', []):
    if not event.get('finished', False):
        next_gw = event['id']
        break

if not next_gw:
    print("No upcoming gameweek found (season may be over)")
    sys.exit(0)

print(f"Next Gameweek: GW{next_gw}")
print(f"Fetching availability signals...")

service = get_press_conference_service()
total = service.run(next_gw, season)

print(f"Total signals stored: {total}")
print("Press conference scrape complete!")
