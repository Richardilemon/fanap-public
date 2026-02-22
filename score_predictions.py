"""
Prediction Scoring Script
Scores pre-GW prediction snapshots against actual results after a gameweek finishes.
Also recalibrates FDR multipliers based on observed bias.
Designed to run as a cron job (Tuesday 06:00 UTC) or manually.

Usage:
    python score_predictions.py           # auto-detect most recently finished GW
    python score_predictions.py --gw 26   # score a specific GW
"""
import sys
import os
import argparse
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
print("PREDICTION SCORING")
print("=" * 70)
print(f"Date: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

parser = argparse.ArgumentParser()
parser.add_argument('--gw', type=int, help='Gameweek to score (default: auto-detect)')
args = parser.parse_args()

season = infer_season()
print(f"Season: {season}")

# Determine which gameweek to score
if args.gw:
    target_gw = args.gw
    print(f"Gameweek: GW{target_gw} (manual)")
else:
    client = FPLAPIClient()
    bootstrap = client.get_bootstrap_static()

    if not bootstrap:
        print("Failed to fetch bootstrap data")
        sys.exit(1)

    # Find the most recently finished gameweek
    target_gw = None
    for event in bootstrap.get('events', []):
        if event.get('finished', False):
            target_gw = event['id']

    if not target_gw:
        print("No finished gameweek found yet")
        sys.exit(0)

    print(f"Gameweek: GW{target_gw} (auto-detected, most recently finished)")

try:
    service = get_prediction_feedback_service()

    # Score predictions
    print(f"\nScoring predictions for GW{target_gw}...")
    count = service.score_predictions(target_gw, season)
    print(f"Scored {count} predictions for GW{target_gw}")

    if count == 0:
        print("WARNING: 0 rows scored. Either:")
        print("  - No snapshot exists for this GW (run snapshot_predictions.py first)")
        print("  - player_gameweek_stats not yet loaded for this GW")
        sys.exit(1)

    # Show summary
    summary = service.get_accuracy_summary(season, gameweeks=1)
    print(f"\nGW{target_gw} Accuracy Summary:")
    print(f"  MAE:     {summary.get('mae', '-')}")
    print(f"  RMSE:    {summary.get('rmse', '-')}")
    print(f"  Bias:    {summary.get('bias', '-')} (+ = overpredicting)")
    print(f"  Samples: {summary.get('sample_size', '-')}")

    # Recalibrate FDR multipliers
    print(f"\nRecalibrating FDR multipliers...")
    changes = service.recalibrate_multipliers(season)
    if changes:
        for bracket, delta in changes.items():
            print(f"  {bracket}: {delta['previous']} → {delta['new']} (bias={delta['bias']}, n={delta['sample_size']})")
    else:
        print("  No adjustments needed (insufficient data or within tolerance)")

    print("\nPrediction scoring complete!")

except Exception as e:
    print(f"Scoring failed: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)
