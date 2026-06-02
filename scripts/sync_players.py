"""
Player sync entrypoint for the fanap-player-sync cron (render.yaml).

Refreshes the players table from FPL bootstrap-static. Run frequently
(every 6h) so volatile fields — status, news, chance_of_playing, now_cost —
stay current between the weekly ETL runs (weekly_update_auto.py).

Reuses the decorated load_players() so the DB connection + upsert logic
stays in one place.

Usage:
    python scripts/sync_players.py
"""
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv
load_dotenv()

from scripts.load_players import fetch_players_data, load_players


def main():
    print("=" * 70)
    print("PLAYER SYNC")
    print("=" * 70)
    print(f"Run at: {datetime.utcnow().isoformat()}Z")

    players_data = fetch_players_data()
    if not players_data:
        print("No players returned from FPL API — nothing to sync.")
        # Not an error: FPL API can be briefly unavailable. Exit 0 so the
        # cron stays healthy and retries on the next schedule.
        sys.exit(0)

    # load_players is decorated with @db_connection_wrapper, which injects
    # the connection as the first arg, so we pass only the players list.
    load_players(players_data)
    print("Player sync complete.")


if __name__ == "__main__":
    main()
