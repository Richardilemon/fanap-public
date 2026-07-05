#!/usr/bin/env python3
"""
Daily season-rollover watcher.

Detects the moment the FPL API starts serving a season the DB hasn't loaded
(the summer flip to new fixtures) and pings Telegram so the rollover runbook
(docs/season_rollover.md) can be run promptly. Until the new season's data is
ingested it re-alerts daily on purpose — the nag stops the moment step 3 of
the runbook (ingestion) lands rows in game_weeks.

Also the trigger to set SEASON_KICKOFF_ISO (landing-page countdown) and to
un-pin anything season-pinned — the alert includes the real GW1 deadline.

Read-only against the DB; exits 0 always (cron-friendly).
"""
import sys
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional, Set

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger("rollover_watch")


def _parse_deadline(deadline_str):
    try:
        return datetime.fromisoformat((deadline_str or '').replace('Z', '+00:00'))
    except ValueError:
        return None


def detect_rollover(bootstrap: Dict, loaded_seasons: Set[str]) -> Optional[Dict]:
    """Return {'season', 'gw1_deadline_iso'} when the API serves an unloaded
    season, else None.

    The API's season is derived from GW1's deadline: a deadline from July
    onward belongs to the season starting that year. Alert only while that
    deadline is still in the future (a fresh, upcoming season) and the DB has
    no rows for it — once ingestion runs, the alert self-silences.
    """
    events = (bootstrap or {}).get('events') or []
    if not events:
        return None

    gw1 = min(events, key=lambda e: e.get('id', 999))
    deadline = _parse_deadline(gw1.get('deadline_time'))
    if deadline is None:
        return None

    if deadline <= datetime.now(timezone.utc):
        return None  # season already underway (or historical) — not a flip

    start_year = deadline.year if deadline.month >= 7 else deadline.year - 1
    api_season = f"{start_year}-{str(start_year + 1)[-2:]}"

    if api_season in loaded_seasons:
        return None

    return {
        'season': api_season,
        'gw1_deadline_iso': deadline.strftime('%Y-%m-%dT%H:%M:%SZ'),
    }


def main() -> int:
    from scripts.fpl_api_client import FPLAPIClient
    from services.db import execute

    try:
        bootstrap = FPLAPIClient().get_bootstrap_static() or {}
    except Exception:
        logger.exception("bootstrap fetch failed")
        return 0

    try:
        rows = execute("SELECT DISTINCT season FROM game_weeks")
        loaded = {r['season'] for r in rows}
    except Exception:
        logger.exception("loaded-seasons query failed")
        return 0

    result = detect_rollover(bootstrap, loaded)
    if not result:
        logger.info("No rollover detected (loaded seasons: %s)", sorted(loaded))
        return 0

    message = (
        f"🔄 FPL API is now serving <b>{result['season']}</b> "
        f"(GW1 deadline {result['gw1_deadline_iso']}), but the DB has no rows "
        f"for it yet.\n\n"
        f"Run the rollover runbook (docs/season_rollover.md): load the new "
        f"season, re-run scripts/rollover_preflight.py, then flip FPL_SEASON. "
        f"Also set SEASON_KICKOFF_ISO for the landing countdown."
    )
    logger.info("ROLLOVER DETECTED: %s — sending Telegram alert", result['season'])
    try:
        from intel.telegram_client import send_warning
        send_warning(message)
    except Exception:
        logger.exception("Telegram alert failed")
    return 0


if __name__ == '__main__':
    sys.exit(main())
