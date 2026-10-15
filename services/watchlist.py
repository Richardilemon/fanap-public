"""
Watchlist identity service.

The in-session watchlist is a flat list of *current-season* FPL element ids
(the form every membership check across the app expects). FPL recycles those
element ids each season, so the DB persists durable records keyed by the
player's permanent ``code`` instead — converted at the persist/sync boundary.

Extracted from routes/my_team.py; conversion behavior is pinned by
tests/test_watchlist_identity.py.
"""
import logging

from flask import session

from scripts.fpl_api_client import FPLAPIClient

logger = logging.getLogger(__name__)

# My Team shows this many watchlist players; every add path enforces it.
WATCHLIST_MAX = 10

_fpl_client = None


def _get_fpl_client() -> FPLAPIClient:
    global _fpl_client
    if _fpl_client is None:
        _fpl_client = FPLAPIClient()
    return _fpl_client


def watchlist_maps(bootstrap):
    """Return (by_id, by_code) lookups over the bootstrap elements."""
    elements = (bootstrap or {}).get('elements', []) or []
    by_id = {e['id']: e for e in elements if 'id' in e}
    by_code = {e['code']: e for e in elements if 'code' in e}
    return by_id, by_code


def session_ids_to_records(ids, by_id):
    """Convert current-season element ids to durable {code, name} records."""
    records = []
    for pid in ids or []:
        el = by_id.get(pid)
        if not el:
            continue
        records.append({'code': el['code'], 'name': el.get('web_name', '')})
    return records


def records_to_session_ids(stored, by_id, by_code):
    """Convert stored watchlist entries to current-season element ids.

    Handles both formats: durable ``{'code': ...}`` records (re-resolved to the
    element holding that permanent code this season) and legacy bare element
    ids (kept only if still present in the current bootstrap). Entries whose
    player is no longer in the bootstrap are dropped; order is preserved and
    duplicates removed.
    """
    ids = []
    for item in stored or []:
        if isinstance(item, dict):
            el = by_code.get(item.get('code'))
            if el:
                ids.append(el['id'])
        else:
            try:
                pid = int(item)
            except (TypeError, ValueError):
                continue
            if pid in by_id:
                ids.append(pid)
    seen, out = set(), []
    for pid in ids:
        if pid not in seen:
            seen.add(pid)
            out.append(pid)
    return out


def dropped_record_names(stored, by_code):
    """Names of stored records whose player is no longer in FPL.

    Covers players whose club left the league (relegation) or who moved
    abroad. Legacy bare ids carry no name, so they are not reported.
    """
    return [
        item.get('name') or 'A player'
        for item in stored or []
        if isinstance(item, dict) and item.get('code') not in by_code
    ]


def add_to_watchlist(player_id) -> str:
    """Add a current-season element id to the session watchlist.

    Returns 'added', 'exists', or 'full' (at WATCHLIST_MAX — rejected rather
    than saved where My Team would never show it). Persists only on 'added'.
    """
    watchlist = session.get('watchlist', [])
    if player_id in watchlist:
        return 'exists'
    if len(watchlist) >= WATCHLIST_MAX:
        return 'full'
    watchlist.append(player_id)
    session['watchlist'] = watchlist
    session.modified = True
    persist_watchlist()
    return 'added'


def pop_dropped_notice() -> list:
    """Names dropped by the last sync, cleared so the notice shows once."""
    return session.pop('watchlist_dropped', None) or []


def persist_watchlist():
    """Save session watchlist to DB (as durable code-keyed records)."""
    user_id = session.get('user_id')
    if not user_id:
        return
    try:
        from services.manager_dna import get_dna_service
        bootstrap = _get_fpl_client().get_bootstrap_static()
        by_id, _ = watchlist_maps(bootstrap)
        if not by_id:
            # Bootstrap unavailable — don't overwrite the stored watchlist with
            # an empty/partial list we can't resolve.
            return
        records = session_ids_to_records(session.get('watchlist', []), by_id)
        get_dna_service().save_watchlist(user_id, records)
    except Exception as e:
        logger.error(f"Error persisting watchlist: {e}")


def sync_watchlist_from_db():
    """On login/connect, merge the stored watchlist into the session.

    Re-resolves durable records to current-season ids and migrates any legacy
    id-only watchlist to the durable format on the way back out.
    """
    user_id = session.get('user_id')
    if not user_id:
        return
    try:
        from services.manager_dna import get_dna_service
        dna_service = get_dna_service()
        bootstrap = _get_fpl_client().get_bootstrap_static()
        by_id, by_code = watchlist_maps(bootstrap)
        if not by_id:
            return  # can't resolve safely without a bootstrap
        stored = dna_service.get_watchlist(user_id)
        db_ids = records_to_session_ids(stored, by_id, by_code)
        dropped = dropped_record_names(stored, by_code)
        if dropped:
            # Shown once on My Team (see pop_dropped_notice).
            session['watchlist_dropped'] = dropped
        # Union, preserving order (session first, then DB additions)
        merged = list(session.get('watchlist', []))
        for pid in db_ids:
            if pid not in merged:
                merged.append(pid)
        session['watchlist'] = merged
        session.modified = True
        # Save merged result back in durable record form.
        dna_service.save_watchlist(user_id, session_ids_to_records(merged, by_id))
    except Exception as e:
        logger.error(f"Error syncing watchlist from DB: {e}")
