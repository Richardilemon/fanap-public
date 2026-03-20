#!/usr/bin/env python3
"""
Pre-compute per-user GW insights (DNA, etc.) for all users.
Usage: python scripts/compute_gw_insights.py --gw 28
"""
import argparse
import sys
import os

# Allow imports from project root
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from dotenv import load_dotenv

load_dotenv()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--gw', type=int, required=True, help='Gameweek number')
    args = parser.parse_args()

    from services.db import execute
    from services.computed_insights import compute_for_user

    users = execute("SELECT id FROM users ORDER BY id")
    print(f"Computing GW {args.gw} insights for {len(users)} users...")

    ok = 0
    for row in users:
        uid = row['id']
        try:
            compute_for_user(uid, args.gw)
            ok += 1
        except Exception as e:
            print(f"  WARN user {uid}: {e}")

    print(f"Done. {ok}/{len(users)} users computed.")


if __name__ == '__main__':
    main()
