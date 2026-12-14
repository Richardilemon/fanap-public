"""
intel/gw_tracking.py — automated pre/post-GW tracking for the public record.

The captain-call scorecard grades Fanap's *pre-deadline* picks (the pre-GW
snapshot) against what happened. Snapshots used to be local JSON files captured
by hand, so a missed week left a permanent gap (2026-27 GW1-7). They now live
in gw_pregw_snapshot and are captured by a scheduled GitHub Actions job,
together with the per-player prediction snapshot (prediction_snapshots):

    python -m intel.gw_tracking pre    # capture/refresh both if a deadline is due
    python -m intel.gw_tracking post   # recap every final GW that has one

Hard rule: nothing is stored at or after its deadline, and a GW with no
snapshot is never recapped — the public record must not contain hindsight.

Always-have-a-snapshot strategy: the job runs every 3h and captures whenever
the NEXT GW's deadline is within 48h (GitHub has run scheduled jobs up to ~12h
late and drops most 3-hourly runs), refreshing on each later run so the newest pre-deadline capture wins.
If a capture is still missing 6h before the deadline the job fails loudly so
someone can run it by hand in time.
"""
import argparse
import json
import logging
import sys
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)

# Capture/refresh once the deadline is this close. 48h, not 24h: GitHub ran
# only 2-4 of the 8 daily 3-hourly runs in Nov 2026, so 24h gave ~2-3
# attempts per deadline. Later runs refresh, so the newest capture still wins.
CAPTURE_WINDOW = timedelta(hours=48)
# Still missing this close to the deadline -> fail loudly (alert).
ALARM_BEFORE = timedelta(hours=6)
CAPTAIN_POOL_SIZE = 50


class SnapshotAfterDeadline(Exception):
    """Refused: a pre-GW snapshot taken at/after the deadline is hindsight."""


# --- pure decision logic --------------------------------------------------

def parse_deadline(value: str) -> datetime:
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


def assert_before_deadline(now: datetime, deadline: datetime) -> None:
    if now >= deadline:
        raise SnapshotAfterDeadline(f'snapshot at {now.isoformat()} is not before deadline {deadline.isoformat()}')


def should_capture_pre(now: datetime, deadline: datetime) -> Tuple[bool, str]:
    """Capture (or refresh an existing capture) inside the window, never after."""
    if now >= deadline:
        return False, 'deadline_passed'
    if deadline - now > CAPTURE_WINDOW:
        return False, 'too_early'
    return True, 'capture'


def should_alarm(now: datetime, deadline: datetime, captured: bool) -> bool:
    return not captured and timedelta(0) < deadline - now <= ALARM_BEFORE


def next_deadline(events: Iterable[Dict]) -> Tuple[Optional[int], Optional[datetime]]:
    """The upcoming GW and its deadline — FPL's `is_next`, never the GW being
    played (the old "first unfinished GW" rule picked the live GW after its
    deadline; that is how 2026-27 GW2 was captured mid-match)."""
    for e in events:
        if e.get('is_next') and e.get('deadline_time'):
            return e['id'], parse_deadline(e['deadline_time'])
    return None, None


def gws_needing_recap(events: Iterable[Dict], snapshot_gws: Set[int], recap_gws: Set[int]) -> List[int]:
    """Final GWs (finished + data_checked) with a snapshot but no recap yet."""
    return sorted(
        e['id'] for e in events
        if e.get('finished') and e.get('data_checked')
        and e['id'] in snapshot_gws and e['id'] not in recap_gws
    )


def captain_pool(players: Iterable[Dict], size: int = CAPTAIN_POOL_SIZE) -> List[int]:
    """Top-owned MIDs and FWDs — the realistic captain candidates."""
    pool = [p for p in players if p.get('element_type') in (3, 4)]
    pool.sort(key=lambda p: float(p.get('selected_by_percent') or 0), reverse=True)
    return [p['id'] for p in pool[:size]]


# --- DB store -------------------------------------------------------------

def _db_write(sql, params):
    from services.db import execute_write
    execute_write(sql, params)


def _db_query(sql, params):
    from services.db import execute
    return execute(sql, params)


def store_pregw(season: str, gw: int, data: Dict, captured_at: Optional[datetime] = None) -> None:
    captured_at = captured_at or datetime.now(timezone.utc)
    deadline = parse_deadline(data['deadline'])
    assert_before_deadline(captured_at, deadline)
    _db_write(
        """
        INSERT INTO gw_pregw_snapshot (season, gameweek, captured_at, deadline, data)
        VALUES (%s, %s, %s, %s, %s::jsonb)
        ON CONFLICT (season, gameweek) DO UPDATE SET
            captured_at = EXCLUDED.captured_at,
            deadline    = EXCLUDED.deadline,
            data        = EXCLUDED.data
        """,
        (season, gw, captured_at, deadline, json.dumps(data, default=str)),
    )


def load_pregw(season: str, gw: int) -> Optional[Dict]:
    rows = _db_query(
        "SELECT data FROM gw_pregw_snapshot WHERE season = %s AND gameweek = %s",
        (season, gw),
    )
    if not rows:
        return None
    data = rows[0]['data']
    return json.loads(data) if isinstance(data, str) else data


def snapshot_gameweeks(season: str) -> Set[int]:
    rows = _db_query("SELECT gameweek FROM gw_pregw_snapshot WHERE season = %s", (season,))
    return {r['gameweek'] for r in rows}


def recap_gameweeks(season: str) -> Set[int]:
    rows = _db_query("SELECT gameweek FROM gw_recap WHERE season = %s", (season,))
    return {r['gameweek'] for r in rows}


# --- captain log ----------------------------------------------------------

def _captain_service():
    from services.captain_score import get_captain_score_service
    return get_captain_score_service()


def log_captain_scores(players: Iterable[Dict], gw: int, season: str) -> int:
    """Score the captain pool pre-deadline; rank_candidates writes captain_score_log."""
    ids = captain_pool(players)
    return len(_captain_service().rank_candidates(ids, gw, season))


# --- job entry points -----------------------------------------------------

def _season() -> str:
    from services.season import get_current_season
    return get_current_season()


def _prediction_service():
    from services.prediction_feedback import get_prediction_feedback_service
    return get_prediction_feedback_service()


def capture_predictions(gw: int, season: str, deadline: datetime, now: Optional[datetime] = None) -> int:
    """Per-player prediction snapshot for `gw`, refused at/after the deadline."""
    assert_before_deadline(now or datetime.now(timezone.utc), deadline)
    return _prediction_service().capture_predictions_snapshot(gw, season)


def predictions_captured(season: str, gw: int) -> bool:
    rows = _db_query(
        "SELECT COUNT(*) AS n FROM prediction_snapshots "
        "WHERE season = %s AND gameweek = %s AND prediction_method = 'ppg_x_fdr'",
        (season, gw),
    )
    return bool(rows and rows[0]['n'])


# --- challenger models (docs/model_decisions.md D3) ------------------------
# Shadow captures under their own prediction_method. A failure warns but never
# blocks or alarms the live capture.

HISTORY_FAILURE_LIMIT = 0.02  # share of element-summary fetches allowed to fail


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _fpl_client():
    from scripts.fpl_api_client import FPLAPIClient
    return FPLAPIClient()


def method_captured(season: str, gw: int, method: str) -> bool:
    rows = _db_query(
        "SELECT COUNT(*) AS n FROM prediction_snapshots "
        "WHERE season = %s AND gameweek = %s AND prediction_method = %s",
        (season, gw, method),
    )
    return bool(rows and rows[0]['n'])


def fetch_summaries(client, elements: List[Dict]) -> Dict[int, Dict]:
    """element-summary per player (history and history_past); too many failures
    would skew team strength."""
    out, failed = {}, 0
    for e in elements:
        summary = client.get_player_summary(e['id'])
        if summary is None:
            failed += 1
            continue
        out[e['id']] = summary
    if failed > HISTORY_FAILURE_LIMIT * len(elements):
        raise RuntimeError(f'{failed}/{len(elements)} element-summary fetches failed')
    return out


def fetch_histories(client, elements: List[Dict]) -> Dict[int, List[Dict]]:
    """element-summary history per player."""
    return {pid: s.get('history', []) for pid, s in fetch_summaries(client, elements).items()}


def capture_ep_next(gw: int, season: str, deadline: datetime, bootstrap: Dict,
                    gw_fixtures: List[Dict], clock=_now) -> int:
    from services.xp_models import FPL_EP_NEXT, ep_next
    assert_before_deadline(clock(), deadline)
    return _prediction_service().capture_method_rows(
        gw, season, FPL_EP_NEXT, ep_next(bootstrap), bootstrap, gw_fixtures)


def capture_xg_minutes(gw: int, season: str, deadline: datetime, bootstrap: Dict,
                       fixtures: List[Dict], client=None, clock=_now, summaries_fn=None) -> int:
    """Computed once per GW (histories don't change between captures); later
    runs only refresh chance_of_playing."""
    from services.xp_models import XG_MINUTES_V1, xg_minutes_v1
    assert_before_deadline(clock(), deadline)
    svc = _prediction_service()
    if method_captured(season, gw, XG_MINUTES_V1):
        return svc.refresh_chance(gw, season, XG_MINUTES_V1, bootstrap)
    elements = bootstrap['elements']
    summaries = summaries_fn() if summaries_fn else fetch_summaries(client or _fpl_client(), elements)
    histories = {pid: s.get('history', []) for pid, s in summaries.items()}
    preds = xg_minutes_v1(histories, {e['id']: e['element_type'] for e in elements},
                          {e['id']: e['team'] for e in elements}, fixtures, gw, deadline)
    assert_before_deadline(clock(), deadline)  # the fetch takes minutes
    gw_fixtures = [f for f in fixtures if f.get('event') == gw]
    return svc.capture_method_rows(gw, season, XG_MINUTES_V1, preds, bootstrap, gw_fixtures)


def capture_xg_minutes_v2(gw: int, season: str, deadline: datetime, bootstrap: Dict,
                          fixtures: List[Dict], client=None, clock=_now, summaries_fn=None) -> int:
    """D6 challenger: v1 plus last season's history_past as the prior.
    Computed once per GW; later runs only refresh chance_of_playing."""
    from services import xp_models
    method = xp_models.XG_MINUTES_V2
    assert_before_deadline(clock(), deadline)
    svc = _prediction_service()
    if method_captured(season, gw, method):
        return svc.refresh_chance(gw, season, method, bootstrap)
    elements = bootstrap['elements']
    summaries = summaries_fn() if summaries_fn else fetch_summaries(client or _fpl_client(), elements)
    preds = xp_models.xg_minutes_v2(
        {pid: s.get('history', []) for pid, s in summaries.items()},
        {pid: s.get('history_past', []) for pid, s in summaries.items()},
        {e['id']: e['element_type'] for e in elements},
        {e['id']: e['team'] for e in elements},
        fixtures, gw, deadline, prior_season=xp_models.previous_season_name(season))
    assert_before_deadline(clock(), deadline)  # the fetch takes minutes
    gw_fixtures = [f for f in fixtures if f.get('event') == gw]
    return svc.capture_method_rows(gw, season, method, preds, bootstrap, gw_fixtures)


def capture_challengers(gw: int, season: str, deadline: datetime, bootstrap: Dict) -> List[str]:
    """Run every challenger capture independently; returns the names that failed."""
    from services.xp_models import FPL_EP_NEXT, XG_MINUTES_V1, XG_MINUTES_V2
    try:
        client = _fpl_client()
        fixtures = client.get_fixtures() or []
    except Exception:
        logger.exception('fixtures fetch for challengers failed')
        fixtures, client = [], None
    gw_fixtures = [f for f in fixtures if f.get('event') == gw]

    # Both xG models read element-summary: fetch it at most once (~700 requests).
    cache: Dict[str, Dict] = {}

    def summaries():
        if 'v' not in cache:
            cache['v'] = fetch_summaries(client or _fpl_client(), bootstrap['elements'])
        return cache['v']

    jobs = (
        (FPL_EP_NEXT, lambda: capture_ep_next(gw, season, deadline, bootstrap, gw_fixtures)),
        (XG_MINUTES_V1, lambda: capture_xg_minutes(gw, season, deadline, bootstrap, fixtures,
                                                   client, summaries_fn=summaries)),
        (XG_MINUTES_V2, lambda: capture_xg_minutes_v2(gw, season, deadline, bootstrap, fixtures,
                                                      client, summaries_fn=summaries)),
    )
    failed = []
    for name, job in jobs:
        try:
            n = job()
            if not n:
                raise RuntimeError('no rows')
            print(f'Challenger {name}: {n} players')
        except Exception:
            logger.exception(f'challenger {name} capture failed')
            print(f'::warning::GW{gw} challenger {name} capture failed (live capture unaffected)')
            failed.append(name)
    return failed


def run_pre_job(dry_run: bool = False) -> str:
    """Capture/refresh both pre-deadline snapshots for the next GW if due.

    Exit status matters: raises SystemExit(1) when a capture is still missing
    within ALARM_BEFORE of the deadline, so the workflow's alert fires.
    """
    from intel.fetch import fetch_bootstrap_data
    from intel import pipeline

    bootstrap = fetch_bootstrap_data()
    events = bootstrap['events']
    gw, deadline = next_deadline(events)
    if gw is None:
        print('No upcoming gameweek (season over).')
        return 'no_next_gw'
    season = _season()
    now = datetime.now(timezone.utc)
    capture, reason = should_capture_pre(now, deadline)
    print(f'{season} GW{gw} deadline {deadline.isoformat()} — {reason}')

    if dry_run:
        orig_save = pipeline.save_pregw_snapshot
        pipeline.save_pregw_snapshot = lambda g, d: '(dry run: not saved)'
        try:
            _, data = pipeline.run_pre(gw_override=gw, quiet=True)
        finally:
            pipeline.save_pregw_snapshot = orig_save
        top = [c.get('name') for c in data.get('captain_candidates', [])[:3]]
        print(f'DRY RUN: would store GW{gw} snapshot; top captain candidates: {top}')
        return 'dry_run'
    if not capture:
        return reason

    # Each capture is independent: one failing must not block the other.
    try:
        n = capture_predictions(gw, season, deadline)
        print(f'Prediction snapshot: {n} players')
    except Exception:
        logger.exception('prediction snapshot failed')
    try:
        pipeline.run_pre(gw_override=gw, quiet=True)   # stores via save_pregw_snapshot (guarded)
        print('Pre-GW snapshot stored')
        n = log_captain_scores(bootstrap['elements'], gw, season)
        print(f'Captain scores logged: {n}')
    except Exception:
        logger.exception('pre-GW snapshot failed')
    capture_challengers(gw, season, deadline, bootstrap)

    # Preseason (no GW finished yet) the PPG model has nothing to predict, so
    # an empty prediction snapshot is expected then, not an alarm.
    preseason = not any(e.get('finished') for e in events)
    missing = [name for name, ok in (
        ('pre-GW snapshot', gw in snapshot_gameweeks(season)),
        ('prediction snapshot', preseason or predictions_captured(season, gw)),
    ) if not ok]
    if missing and should_alarm(datetime.now(timezone.utc), deadline, captured=False):
        print(f'::error::GW{gw} deadline {deadline.isoformat()} is <6h away and missing: '
              f'{", ".join(missing)}. Re-run this workflow manually now.')
        raise SystemExit(1)
    return 'captured' if not missing else 'partial'


def gws_needing_scores(events: Iterable[Dict], challenger_gws: Set[int], scored_gws: Set[int]) -> List[int]:
    """Final GWs with challenger predictions that haven't been scored yet."""
    return sorted(
        e['id'] for e in events
        if e.get('finished') and e.get('data_checked')
        and e['id'] in challenger_gws and e['id'] not in scored_gws
    )


def challenger_gameweeks(season: str) -> Set[int]:
    from services.xp_models import CHALLENGERS
    rows = _db_query(
        "SELECT DISTINCT gameweek FROM prediction_snapshots "
        "WHERE season = %s AND prediction_method = ANY(%s)",
        (season, list(CHALLENGERS)),
    )
    return {r['gameweek'] for r in rows}


def scored_gameweeks(season: str) -> Set[int]:
    rows = _db_query("SELECT DISTINCT gameweek FROM model_scores WHERE season = %s", (season,))
    return {r['gameweek'] for r in rows}


def score_models_job(events: List[Dict], season: str) -> List[int]:
    """Score champion + challengers for each final GW not yet scored. Failures
    warn and never block the recap."""
    todo = gws_needing_scores(events, challenger_gameweeks(season), scored_gameweeks(season))
    print(f'{season}: GWs to score for model comparison: {todo or "none"}')
    deadlines = {e['id']: parse_deadline(e['deadline_time']) for e in events if e.get('deadline_time')}
    done = []
    for gw in todo:
        try:
            live = _fpl_client().get_gw_live(gw)
            if not live:
                raise RuntimeError('empty event/live')
            res = _prediction_service().score_models(gw, season, deadlines[gw], live)
            print(f"GW{gw} model scores: {res['scored']}; late (not scored): {res['late'] or 'none'}")
            done.append(gw)
        except Exception:
            logger.exception(f'model scoring GW{gw} failed')
            print(f'::warning::GW{gw} model scoring failed (recap unaffected)')
    return done


def run_post_job() -> List[int]:
    from intel.fetch import fetch_bootstrap_data
    from intel import pipeline

    season = _season()
    events = fetch_bootstrap_data()['events']
    todo = gws_needing_recap(events, snapshot_gameweeks(season), recap_gameweeks(season))
    print(f'{season}: GWs to recap: {todo or "none"}')
    for gw in todo:
        pipeline.run_post(gw_override=gw, quiet=True)
    try:
        score_models_job(events, season)
    except Exception:
        logger.exception('model scoring failed')
        print('::warning::model scoring failed (recap unaffected)')
    return todo


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Automated pre/post-GW tracking')
    parser.add_argument('job', choices=['pre', 'post'])
    parser.add_argument('--dry-run', action='store_true', help='pre only: build the snapshot, store nothing')
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    if args.job == 'pre':
        run_pre_job(dry_run=args.dry_run)
    else:
        run_post_job()
    return 0


if __name__ == '__main__':
    sys.exit(main())
