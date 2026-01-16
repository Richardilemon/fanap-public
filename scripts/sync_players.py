#!/usr/bin/env python3
"""
Sync players from FPL API to database.
Run this periodically to keep player teams up to date after transfers.
"""
import os
import sys

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv
load_dotenv()

from scripts.load_players import fetch_players_data, load_players


def main():
    print("Starting player sync...")

    # Fetch players from FPL API
    players = fetch_players_data()
    if not players:
        print("ERROR: Failed to fetch players from FPL API")
        sys.exit(1)

    print(f"Fetched {len(players)} players from FPL API")

    # Load into database
    try:
        load_players(players)
        print("SUCCESS: Player sync completed")
    except Exception as e:
        print(f"ERROR: Failed to load players: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
