"""
scripts/backfill_gw_recap.py — Load existing gw*_postgw.json files into the gw_recap DB table.
Run once: python scripts/backfill_gw_recap.py
"""
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from services.db import execute_write

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'data')


def backfill():
    pattern = os.path.join(DATA_DIR, 'gw*_postgw.json')
    paths = sorted(glob.glob(pattern))

    if not paths:
        print("No postgw JSON files found in data/")
        return

    for path in paths:
        basename = os.path.basename(path)
        m = re.match(r'^gw(\d+)_postgw\.json$', basename)
        if not m:
            print(f"  Skipping {basename} (can't parse GW number)")
            continue
        try:
            gw = int(m.group(1))
        except ValueError:
            print(f"  Skipping {basename} (can't parse GW number)")
            continue

        with open(path) as f:
            raw = json.load(f)

        captain_results    = raw.get('captain_results', [])
        kneejerk_sells     = raw.get('kneejerk_results', {}).get('kneejerk_sells', [])
        mispricing_results = raw.get('mispricing_results', [])
        tweet_summaries    = raw.get('tweet_summaries', [])
        generated_at       = raw.get('generated_at')
        # Legacy postgw JSON predates the season field; these all belong to
        # 2025-26. The live pipeline (intel/pipeline.py) stamps season via
        # infer_season(), so this fallback only affects historical re-imports.
        season             = raw.get('season', '2025-26')

        execute_write(
            """
            INSERT INTO gw_recap (season, gameweek, generated_at, captain_results, kneejerk_sells, mispricing_results, tweet_summaries)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (season, gameweek) DO UPDATE SET
                generated_at       = EXCLUDED.generated_at,
                captain_results    = EXCLUDED.captain_results,
                kneejerk_sells     = EXCLUDED.kneejerk_sells,
                mispricing_results = EXCLUDED.mispricing_results,
                tweet_summaries    = EXCLUDED.tweet_summaries
            """,
            (
                season,
                gw,
                generated_at,
                json.dumps(captain_results),
                json.dumps(kneejerk_sells),
                json.dumps(mispricing_results),
                json.dumps(tweet_summaries),
            )
        )
        print(f"  GW{gw}: {len(captain_results)} captain results, {len(kneejerk_sells)} kneejerk sells — OK")

    print("Backfill complete.")


if __name__ == '__main__':
    backfill()
