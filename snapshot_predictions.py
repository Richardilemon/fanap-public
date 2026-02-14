"""
Prediction Snapshot Script
Captures PPG x FDR predictions for all players before a gameweek deadline.
Designed to run as a cron job (Friday 18:00 UTC) or manually.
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
from services.prediction_feedback import get_prediction_feedback_service

print("=" * 70)
print("PREDICTION SNAPSHOT")
print("=" * 70)
print(f"Date: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

season = infer_season()
print(f"Season: {season}")

# Determine next gameweek
client = FPLAPIClient()
bootstrap = client.get_bootstrap_static()

if not bootstrap:
    print("Failed to fetch bootstrap data")
    sys.exit(1)

# Find next unfinished gameweek
next_gw = None
for event in bootstrap.get('events', []):
    if not event.get('finished', False):
        next_gw = event['id']
        break

if not next_gw:
    print("No upcoming gameweek found (season may be over)")
    sys.exit(0)

print(f"Next Gameweek: GW{next_gw}")
print(f"Capturing predictions...")

try:
    service = get_prediction_feedback_service()
    count = service.capture_predictions_snapshot(next_gw, season)
    print(f"Captured {count} player predictions for GW{next_gw}")
    print("Prediction snapshot complete!")
except Exception as e:
    print(f"Snapshot failed: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)
