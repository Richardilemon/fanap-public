# services/report_card_loader.py
"""
Decision report card: data loading and caching (spec §4).

Fetches public FPL data for any Team ID, picks the frozen xP source per
gameweek (live pre-deadline snapshot, else the labelled GW2-7 rebuild), grades
with services.report_card, and caches final gameweeks in report_cards.
Never stores the manager's real name: only the team name leaves get_team_info.
"""
import json
import logging
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

import requests

from scripts.fpl_api_client import FPL_BASE_URL
from services.db import execute, execute_write
from services.report_card import GRADING_VERSION, grade_gameweek, summarise

logger = logging.getLogger(__name__)

LIVE, REBUILT = 'ppg_x_fdr', 'ppg_x_fdr_reconstructed'

# event/{gw}/live for final GWs never changes; share it across lookups.
_LIVE_CACHE: Dict[Tuple[str, int], dict] = {}


class ReportCardError(Exception):
    pass


class TeamNotFound(ReportCardError):
    pass


class FPLUnavailable(ReportCardError):
    pass


def _parse_deadline(s: str) -> datetime:
    return datetime.strptime(s, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)


def final_gameweeks(bootstrap: dict) -> List[int]:
    return sorted(e['id'] for e in bootstrap.get('events', [])
                  if e.get('finished') and e.get('data_checked') and e['id'] >= 2)


def deadlines(bootstrap: dict) -> Dict[int, datetime]:
    return {e['id']: _parse_deadline(e['deadline_time'])
            for e in bootstrap.get('events', []) if e.get('deadline_time')}


def load_xp(season: str, gw: int, deadline: datetime):
    """(xp, chance, reconstructed) for a GW, or None if no usable predictions.
    Live rows count only if captured before the deadline."""
    rows = execute(
        "SELECT player_id, predicted_points, chance_of_playing, prediction_method, created_at "
        "FROM prediction_snapshots "
        "WHERE season = %s AND gameweek = %s AND prediction_method IN (%s, %s)",
        (season, gw, LIVE, REBUILT),
    )
    by_method: Dict[str, list] = {}
    for r in rows:
        by_method.setdefault(r['prediction_method'], []).append(r)

    live = by_method.get(LIVE, [])
    if live:
        first = max(r['created_at'] for r in live).replace(tzinfo=timezone.utc)
        if first < deadline:
            return _maps(live) + (False,)
    if by_method.get(REBUILT):
        return _maps(by_method[REBUILT]) + (True,)
    return None


def gameweeks_with_predictions(season: str, gws: List[int]) -> set:
    """Subset of gws that have any usable prediction rows (one query). Does not
    apply load_xp's live-before-deadline rule: a GW whose only rows are late
    live ones still counts here and then yields no_predictions via load_xp."""
    if not gws:
        return set()
    rows = execute(
        "SELECT DISTINCT gameweek FROM prediction_snapshots "
        "WHERE season = %s AND gameweek = ANY(%s) AND prediction_method IN (%s, %s)",
        (season, list(gws), LIVE, REBUILT),
    )
    return {r['gameweek'] for r in rows}


def _maps(rows):
    xp = {r['player_id']: float(r['predicted_points']) for r in rows}
    chance = {r['player_id']: r['chance_of_playing'] for r in rows
              if r['chance_of_playing'] is not None}
    return xp, chance


def cached_cards(team_id: int, season: str) -> Dict[int, dict]:
    rows = execute(
        "SELECT gameweek, payload FROM report_cards "
        "WHERE season = %s AND team_id = %s AND grading_version = %s",
        (season, team_id, GRADING_VERSION),
    )
    return {r['gameweek']: r['payload'] for r in rows}


def _entry_is_missing(team_id: int) -> bool:
    """True only on a confirmed HTTP 404; any other failure is not 'not found'."""
    try:
        return requests.get(f"{FPL_BASE_URL}/entry/{team_id}/", timeout=10).status_code == 404
    except Exception:
        return False


def _live(client, season: str, gw: int) -> dict:
    key = (season, gw)
    if key not in _LIVE_CACHE:
        live = client.get_gw_live(gw)
        if not live:
            raise FPLUnavailable(f'event/{gw}/live')
        _LIVE_CACHE[key] = live
    return _LIVE_CACHE[key]


def _grade_one(client, season, gw, deadline, team_name, picks_data, transfers, names):
    base = {'gameweek': gw, 'team_name': team_name, 'reconstructed': False,
            'result': None, 'summary': None, 'names': {}}
    preds = load_xp(season, gw, deadline)
    if preds is None:
        return dict(base, status='no_predictions')
    xp, chance, rebuilt = preds
    live = _live(client, season, gw)
    gw_transfers = [{'element_in': t['element_in'], 'element_out': t['element_out']}
                    for t in transfers if t.get('event') == gw]
    result = grade_gameweek(
        picks=picks_data['picks'], transfers=gw_transfers,
        chip=picks_data.get('active_chip'),
        hit_cost=(picks_data.get('entry_history') or {}).get('event_transfers_cost', 0),
        xp=xp, chance=chance,
        actual={k: v.get('total_points', 0) for k, v in live.items()},
        minutes={k: v.get('minutes', 0) for k, v in live.items()},
    )
    # Nothing graded (no captain, no graded transfer): a summary would be a fiction.
    gradable = result['captain'] is not None or any(t['graded'] for t in result['transfers'])
    involved = {p['element'] for p in picks_data['picks']}
    involved |= {e for t in gw_transfers for e in (t['element_in'], t['element_out'])}
    return dict(base, status='graded', reconstructed=rebuilt, result=result,
                summary=summarise(result) if gradable else None,
                names={str(e): names.get(e, str(e)) for e in involved})


def get_season_cards(team_id: int, season: str, bootstrap: dict, client) -> Dict[int, dict]:
    """Every final GW's payload for a team. Cached GWs cost no FPL calls; new
    ones are written only once all of them computed without an FPL error."""
    finals = final_gameweeks(bootstrap)
    cards = {g: p for g, p in cached_cards(team_id, season).items() if g in finals}
    missing = [g for g in finals if g not in cards]
    if not missing:
        return cards

    with_preds = gameweeks_with_predictions(season, missing)
    needs_fpl = [g for g in missing if g in with_preds]
    fresh: Dict[int, dict] = {}

    def no_preds(gw, team_name):
        return {'gameweek': gw, 'team_name': team_name, 'status': 'no_predictions',
                'reconstructed': False, 'result': None, 'summary': None, 'names': {}}

    if not needs_fpl and cards:
        # Nothing to grade: no FPL calls at all; reuse a cached team name.
        team_name = str(next(iter(cards.values())).get('team_name') or f'Team {team_id}')
        for gw in missing:
            fresh[gw] = no_preds(gw, team_name)
        cards.update(fresh)
        return cards

    entry = client.get_team_info(team_id)
    if not entry:
        if _entry_is_missing(team_id):
            raise TeamNotFound(team_id)
        raise FPLUnavailable('entry')
    team_name = str(entry.get('name') or f'Team {team_id}')
    started = int(entry.get('started_event') or 1)

    names = {e['id']: e.get('web_name', str(e['id'])) for e in bootstrap.get('elements', [])}
    dls = deadlines(bootstrap)
    transfers = None
    for gw in missing:
        if gw not in with_preds:
            fresh[gw] = no_preds(gw, team_name)
            continue
        if gw < started:
            fresh[gw] = {'gameweek': gw, 'team_name': team_name, 'status': 'not_played',
                         'reconstructed': False, 'result': None, 'summary': None, 'names': {}}
            continue
        picks_data = client.get_team_picks(team_id, gw)
        if not picks_data or 'picks' not in picks_data:
            raise FPLUnavailable(f'picks gw{gw}')
        if transfers is None:
            transfers = client.get_team_transfers(team_id)
            if transfers is None:
                raise FPLUnavailable('transfers')
        fresh[gw] = _grade_one(client, season, gw, dls[gw], team_name,
                               picks_data, transfers, names)

    for gw, payload in fresh.items():
        if payload['status'] == 'no_predictions':
            continue
        execute_write(
            "INSERT INTO report_cards "
            "(season, team_id, gameweek, grading_version, team_name, payload, reconstructed) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (season, team_id, gameweek, grading_version) DO UPDATE SET "
            "team_name = EXCLUDED.team_name, payload = EXCLUDED.payload, "
            "reconstructed = EXCLUDED.reconstructed, computed_at = NOW()",
            (season, team_id, gw, GRADING_VERSION, team_name,
             json.dumps(payload), payload['reconstructed']),
        )
    cards.update(fresh)
    return cards
