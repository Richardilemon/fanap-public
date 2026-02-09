"""
Backfill a specific gameweek's player stats.
Usage: python backfill_gameweek.py <gameweek_number>
"""
import sys
from pathlib import Path

project_root = Path(__file__).parent
sys.path.insert(0, str(project_root))
sys.path.insert(0, str(project_root / 'scripts'))

from dotenv import load_dotenv
load_dotenv()

from scripts.fpl_api_client import FPLAPIClient
from scripts.fpl_api_parsers import create_player_name_map, parse_fpl_player_gameweek_stats_with_names
from scripts.load_player_gameweek_stats import load_player_gameweek_stats

if len(sys.argv) < 2:
    print("Usage: python backfill_gameweek.py <gameweek_number>")
    sys.exit(1)

target_gw = int(sys.argv[1])
print(f"Backfilling GW{target_gw}...")

client = FPLAPIClient()
bootstrap = client.get_bootstrap_static()
if not bootstrap:
    print("Failed to fetch bootstrap data")
    sys.exit(1)

name_map = create_player_name_map(bootstrap)
player_ids = [p['id'] for p in bootstrap['elements']]
print(f"Fetching stats for {len(player_ids)} players...")

player_stats = client.get_all_player_gameweek_stats(player_ids)
if not player_stats:
    print("Failed to fetch player stats")
    sys.exit(1)

stats_parsed = parse_fpl_player_gameweek_stats_with_names(player_stats, name_map)
gw_stats = [stat for stat in stats_parsed if stat[1] == target_gw]
print(f"Found {len(gw_stats)} records for GW{target_gw}")

if gw_stats:
    load_player_gameweek_stats(gw_stats)
    print(f"GW{target_gw} backfill complete!")
else:
    print(f"No data found for GW{target_gw}")
    sys.exit(1)
