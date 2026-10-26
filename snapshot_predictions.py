"""
Prediction Snapshot Script
Captures PPG x FDR predictions for all players for the NEXT gameweek, before
its deadline. Normally run by the 3-hourly pre-deadline workflow
(.github/workflows/intel-pregw.yml via `python -m intel.gw_tracking pre`);
this script is the manual equivalent.

Refuses to run at/after the deadline: it targets FPL's `is_next` GW (never the
GW being played) and the capture is guarded — see intel/gw_tracking.py.
"""
import sys
from pathlib import Path

project_root = Path(__file__).parent
sys.path.insert(0, str(project_root))
sys.path.insert(0, str(project_root / 'scripts'))

from dotenv import load_dotenv
load_dotenv()

from scripts.fpl_api_client import FPLAPIClient
from services.season import get_current_season
from intel import gw_tracking

season = get_current_season()
bootstrap = FPLAPIClient().get_bootstrap_static()
if not bootstrap:
    print("Failed to fetch bootstrap data")
    sys.exit(1)

gw, deadline = gw_tracking.next_deadline(bootstrap.get('events', []))
if gw is None:
    print("No upcoming gameweek found (season may be over)")
    sys.exit(0)

print(f"Season {season} — capturing predictions for GW{gw} (deadline {deadline.isoformat()})")
try:
    count = gw_tracking.capture_predictions(gw, season, deadline)
except gw_tracking.SnapshotAfterDeadline as e:
    print(f"Refused: {e}")
    sys.exit(1)
print(f"Captured {count} player predictions for GW{gw}")
