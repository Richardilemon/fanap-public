"""One-time migration: legacy id-only watchlists -> durable code records.

User watchlists were stored as a list of FPL *element ids* in
``users.settings->'watchlist'``. FPL recycles those ids each season, so after a
rollover a saved id silently points at a different player. This converts each
legacy watchlist to durable records ``[{"code": <permanent code>, "name": ...}]``
keyed by the player's permanent ``code``, resolved via the *current* bootstrap.

Run this while the FPL API is still serving the season the saved ids belong to
(i.e. before the rollover), otherwise the ids can no longer be resolved
correctly. Idempotent: watchlists already in record form are skipped.

Usage:
    python scripts/migrate_watchlist_to_codes.py            # migrate all users
    python scripts/migrate_watchlist_to_codes.py --dry-run  # report only
"""
import os
import sys
import json
import argparse

import psycopg2
from psycopg2.extras import RealDictCursor

# Ensure project root is on path when run directly.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv
from scripts.fpl_api_client import FPLAPIClient

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")


def _is_legacy(watchlist) -> bool:
    """True if the stored watchlist is the old id-only list (needs migrating)."""
    return isinstance(watchlist, list) and any(
        not isinstance(item, dict) for item in watchlist
    )


def migrate(dry_run: bool = False) -> None:
    if not DATABASE_URL:
        raise SystemExit("DATABASE_URL not set")

    bootstrap = FPLAPIClient().get_bootstrap_static()
    elements = (bootstrap or {}).get("elements") if bootstrap else None
    if not elements:
        raise SystemExit("Could not fetch FPL bootstrap — aborting (cannot resolve ids).")
    by_id = {e["id"]: e for e in elements}

    conn = psycopg2.connect(DATABASE_URL, sslmode="require")
    migrated = skipped = dropped = 0
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT id, settings->'watchlist' AS watchlist "
                "FROM users WHERE settings ? 'watchlist'"
            )
            rows = cur.fetchall()

        for row in rows:
            wl = row["watchlist"]
            if isinstance(wl, str):
                wl = json.loads(wl)
            if not isinstance(wl, list) or not wl:
                skipped += 1
                continue
            if not _is_legacy(wl):
                skipped += 1
                continue

            records = []
            for item in wl:
                if isinstance(item, dict):  # already a record, keep as-is
                    records.append(item)
                    continue
                try:
                    pid = int(item)
                except (TypeError, ValueError):
                    continue
                el = by_id.get(pid)
                if el:
                    records.append({"code": el["code"], "name": el.get("web_name", "")})
                else:
                    dropped += 1

            print(f"user {row['id']}: {len(wl)} ids -> {len(records)} records")
            if not dry_run:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE users SET settings = jsonb_set("
                        "COALESCE(settings, '{}'), '{watchlist}', %s::jsonb) WHERE id = %s",
                        (json.dumps(records), row["id"]),
                    )
            migrated += 1

        if not dry_run:
            conn.commit()
    finally:
        conn.close()

    verb = "would migrate" if dry_run else "migrated"
    print(f"\nDone: {verb} {migrated} watchlist(s), skipped {skipped}, "
          f"dropped {dropped} unresolvable id(s).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="report only, no writes")
    args = parser.parse_args()
    migrate(dry_run=args.dry_run)
