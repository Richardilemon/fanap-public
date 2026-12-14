"""
Challenger xP models (docs/model_decisions.md, D3). Pure functions, no I/O.

Each model is frozen under its prediction_method name: changing a formula
means a new name (e.g. xg_minutes_v2), never an edit here. xg_minutes_v1 is the
round 1 experiment's formula, ported unchanged; the target GW's fixtures come
from the fixture list because, at the deadline, they haven't been played yet.
"""
import math
import statistics
from datetime import datetime, timezone
from typing import Dict, List, Optional

XG_MINUTES_V1 = 'xg_minutes_v1'
XG_MINUTES_V2 = 'xg_minutes_v2'
FPL_EP_NEXT = 'fpl_ep_next'
CHALLENGERS = (XG_MINUTES_V1, XG_MINUTES_V2, FPL_EP_NEXT)

_GOAL = {1: 6, 2: 6, 3: 5, 4: 4}
_CS = {1: 4, 2: 4, 3: 1, 4: 0}
_PRIOR_G = {1: 0.0, 2: 0.04, 3: 0.12, 4: 0.30}
_PRIOR_A = {1: 0.01, 2: 0.06, 3: 0.12, 4: 0.10}
_SHRINK_MIN = 270     # minutes of positional prior on per-90 rates
_TEAM_PRIOR = 3       # matches of league-average prior on team xG rates


def _ko(s: str) -> datetime:
    return datetime.strptime(s, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)


def _f(v) -> float:
    return float(v or 0)


def _team_strength(histories, fixtures_by_id, deadline):
    """Per-match xG for (att) and against (dfn) by team, before the deadline,
    shrunk to the league mean."""
    team_fx = {}
    for rows in histories.values():
        for h in rows:
            f = fixtures_by_id.get(h.get('fixture'))
            if not f or not h.get('kickoff_time') or _ko(h['kickoff_time']) >= deadline:
                continue
            team = f['team_h'] if h['was_home'] else f['team_a']
            k = (h['fixture'], team)
            team_fx.setdefault(k, [0.0, h['opponent_team']])
            team_fx[k][0] += _f(h.get('expected_goals'))
    xf, xa, n = {}, {}, {}
    for (_, team), (xg, opp) in team_fx.items():
        xf[team] = xf.get(team, 0) + xg
        n[team] = n.get(team, 0) + 1
        xa[opp] = xa.get(opp, 0) + xg
    league = (sum(xf.values()) / max(1, sum(n.values()))) or 1.3
    w = _TEAM_PRIOR
    teams = set(n) | set(xa)
    att = {t: (xf.get(t, 0) + w * league) / (n.get(t, 0) + w) for t in teams}
    dfn = {t: (xa.get(t, 0) + w * league) / (n.get(t, 0) + w) for t in teams}
    return att, dfn, league


def _rates(rows, p, deadline) -> Optional[dict]:
    past = sorted((h for h in rows if h.get('kickoff_time') and _ko(h['kickoff_time']) < deadline),
                  key=lambda h: h['kickoff_time'])
    if not past:
        return None
    mins = [h['minutes'] for h in past[-4:]]
    tm = sum(h['minutes'] for h in past)
    sh = _SHRINK_MIN
    return {
        'p_play': sum(x > 0 for x in mins) / len(mins),
        'p60': sum(x >= 60 for x in mins) / len(mins),
        'share': statistics.fmean(mins) / 90,
        'g90': (sum(_f(h.get('expected_goals')) for h in past) * 90 + _PRIOR_G[p] * sh) / (tm + sh),
        'a90': (sum(_f(h.get('expected_assists')) for h in past) * 90 + _PRIOR_A[p] * sh) / (tm + sh),
        'bonus90': sum(h.get('bonus', 0) for h in past) * 90 / (tm + sh),
        'dc90': sum(h.get('defensive_contribution', 0) or 0 for h in past) * 90 / (tm + sh),
    }


def _fixture_points(r, p, team, home, opp, att, dfn, league) -> float:
    hf = 1.08 if home else 0.93
    a_mult = hf * dfn.get(opp, league) / league                    # weak defence -> more goals
    conc = att.get(opp, league) * dfn.get(team, league) / league / hf  # expected goals conceded
    pts = r['p_play'] + r['p60']
    pts += r['share'] * a_mult * (r['g90'] * _GOAL[p] + r['a90'] * 3)
    pts += r['p60'] * _CS[p] * math.exp(-conc)
    if p in (1, 2):
        pts -= r['share'] * conc / 2                                # -1 per 2 conceded, approx.
    pts += r['share'] * r['bonus90']
    thr = 10 if p == 2 else 12
    if p in (2, 3, 4) and r['dc90'] > 0:
        pts += 2 * r['share'] * min(1.0, max(0.0, (r['dc90'] - thr * 0.6) / (thr * 0.8)))
    return pts


def xg_minutes_v1(histories: Dict[int, List[dict]], positions: Dict[int, int],
                  teams: Dict[int, int], fixtures: List[dict], gw: int,
                  deadline: datetime) -> Dict[int, float]:
    """xP for `gw` from element-summary histories, using only matches before
    `deadline`. positions: element_type (1 GK .. 4 FWD); teams: current team id.
    Players with no past match or no fixture in `gw` get no prediction."""
    fixtures_by_id = {f['id']: f for f in fixtures}
    att, dfn, league = _team_strength(histories, fixtures_by_id, deadline)
    gw_fixtures = [f for f in fixtures if f.get('event') == gw]
    out = {}
    for pid, rows in histories.items():
        p, team = positions.get(pid), teams.get(pid)
        mine = [f for f in gw_fixtures if team in (f['team_h'], f['team_a'])]
        if not p or not mine:
            continue
        r = _rates(rows, p, deadline)
        if r is None:
            continue
        xp = 0.0
        for f in mine:
            home = f['team_h'] == team
            opp = f['team_a'] if home else f['team_h']
            xp += _fixture_points(r, p, team, home, opp, att, dfn, league)
        out[pid] = round(xp, 2)
    return out


# --- xg_minutes_v2 (docs/model_decisions.md D6) ------------------------------
# v1 plus a last-season prior. v1 above is untouched. No bias correction: FPL
# points are skewed (median below mean) and the rule grades absolute error, so
# scaling predictions up to the mean makes them worse (D6).

_V2_PRIOR_MIN = 900   # last-season minutes required, and the prior's weight


def previous_season_name(season: str) -> str:
    """Season 2026-27 -> 2025/26, the format of element-summary history_past season_name."""
    start = int(season[:4]) - 1
    return f"{start}/{str(start + 1)[2:]}"


def _season_prior(past_rows, prior_season: str) -> Optional[dict]:
    """Per-90 xG, xA and bonus from `prior_season`, if it has enough minutes."""
    row = next((r for r in past_rows or [] if r.get('season_name') == prior_season), None)
    if not row or (row.get('minutes') or 0) < _V2_PRIOR_MIN:
        return None
    m = row['minutes']
    return {'g90': _f(row.get('expected_goals')) * 90 / m,
            'a90': _f(row.get('expected_assists')) * 90 / m,
            'bonus90': (row.get('bonus') or 0) * 90 / m}


def _rates_v2(rows, past_rows, p, deadline, prior_season) -> Optional[dict]:
    r = _rates(rows, p, deadline)   # minutes, start rate, dc90 exactly as v1
    if r is None:
        return r
    prior = _season_prior(past_rows, prior_season)
    if prior is None:
        return r                    # v1's positional prior (bonus prior 0)
    past = [h for h in rows if h.get('kickoff_time') and _ko(h['kickoff_time']) < deadline]
    tm, w = sum(h['minutes'] for h in past), _V2_PRIOR_MIN
    r['g90'] = (sum(_f(h.get('expected_goals')) for h in past) * 90 + prior['g90'] * w) / (tm + w)
    r['a90'] = (sum(_f(h.get('expected_assists')) for h in past) * 90 + prior['a90'] * w) / (tm + w)
    r['bonus90'] = (sum(h.get('bonus', 0) for h in past) * 90 + prior['bonus90'] * w) / (tm + w)
    return r


def xg_minutes_v2(histories: Dict[int, List[dict]], past_seasons: Dict[int, List[dict]],
                  positions: Dict[int, int], teams: Dict[int, int], fixtures: List[dict],
                  gw: int, deadline: datetime, prior_season: str) -> Dict[int, float]:
    """xg_minutes_v1 with each player's `prior_season` (element-summary
    history_past) as the prior on xG/xA/bonus per 90."""
    fixtures_by_id = {f['id']: f for f in fixtures}
    att, dfn, league = _team_strength(histories, fixtures_by_id, deadline)
    gw_fixtures = [f for f in fixtures if f.get('event') == gw]
    out = {}
    for pid, rows in histories.items():
        p, team = positions.get(pid), teams.get(pid)
        mine = [f for f in gw_fixtures if team in (f['team_h'], f['team_a'])]
        if not p or not mine:
            continue
        r = _rates_v2(rows, past_seasons.get(pid), p, deadline, prior_season)
        if r is None:
            continue
        xp = 0.0
        for f in mine:
            home = f['team_h'] == team
            opp = f['team_a'] if home else f['team_h']
            xp += _fixture_points(r, p, team, home, opp, att, dfn, league)
        out[pid] = round(xp, 2)
    return out


def ep_next(bootstrap: dict) -> Dict[int, float]:
    """FPL's own ep_next per element; elements without a numeric value are skipped."""
    out = {}
    for e in bootstrap.get('elements', []):
        try:
            out[e['id']] = float(e['ep_next'])
        except (TypeError, ValueError, KeyError):
            continue
    return out


# --- scoring ----------------------------------------------------------------

CHAMPION = 'ppg_x_fdr'
SCORED_METHODS = (CHAMPION,) + CHALLENGERS
# Methods whose prediction already includes availability: compared raw.
_RAW_METHODS = {FPL_EP_NEXT}


def benchmark(method: str, predicted: float, chance: Optional[int]) -> float:
    """The prediction as it is compared: fanap's models are discounted by the
    deadline chance of playing, as the report card does (NULL = 100)."""
    if method in _RAW_METHODS:
        return float(predicted)
    return float(predicted) * (100 if chance is None else chance) / 100


def score_rows(rows: List[dict], live: Dict[int, dict], deadline: datetime):
    """(scored, late_methods). rows: prediction_snapshots rows (player_id,
    prediction_method, predicted_points, chance_of_playing, created_at in UTC).
    A method counts only if every one of its rows was saved before the deadline
    (rule 4 of the decision log). Players absent from `live` are skipped."""
    by_method: Dict[str, List[dict]] = {}
    for r in rows:
        by_method.setdefault(r['prediction_method'], []).append(r)
    scored, late = [], []
    for method, mrows in sorted(by_method.items()):
        last = max(r['created_at'] for r in mrows)
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        if last >= deadline:
            late.append(method)
            continue
        for r in mrows:
            stats = live.get(r['player_id'])
            if stats is None:
                continue
            scored.append((r['player_id'], method,
                           round(benchmark(method, r['predicted_points'], r['chance_of_playing']), 2),
                           int(stats.get('total_points', 0)), int(stats.get('minutes', 0))))
    return scored, late
