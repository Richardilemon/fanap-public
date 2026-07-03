"""
intel/analyse.py — Analysis and lookup-building functions.
"""

import logging

logger = logging.getLogger(__name__)

# Mispricing flag tuning. The flag ranks players by xGI/90; to avoid rewarding
# sub specialists whose per-90 is inflated by short, high-leverage cameos, we
# rank on *start-only* xGI/90 and gate on a recent start-share guard.
MISPRICE_START_MIN = 450        # min start-minutes for a meaningful per-90 sample
MISPRICE_START_SHARE_MIN = 0.5  # must have started >= half of the recent window
MISPRICE_RECENT_WINDOW = 6      # gameweeks in the recent start-share window
MISPRICE_MIN_XGI_PER_90 = 0.40  # absolute floor: only surface genuinely high output
MISPRICE_GAP_MIN = 20           # min (own_rank - xgi_rank) gap to call it underpriced


def safe_float(value, default=0.0):
    try:
        return float(value) if value is not None else default
    except (ValueError, TypeError):
        return default


def safe_int(value, default=0):
    try:
        return int(value) if value is not None else default
    except (ValueError, TypeError):
        return default


def normalize(value, all_values):
    """Normalise value to 0-100 based on max of all_values."""
    max_val = max(all_values) if all_values else 1
    if max_val == 0:
        return 0.0
    return min(100.0, max(0.0, (value / max_val) * 100))


def xgi_per_90(player):
    """Season xGI per 90 minutes played."""
    xgi = safe_float(player.get('expected_goal_involvements'))
    mins = max(safe_int(player.get('minutes')), 1)
    return (xgi / mins) * 90


def get_current_gameweek(events):
    for event in events:
        if event.get('is_next'):
            return event['id']
    for event in events:
        if event.get('is_current') and not event.get('finished'):
            return event['id']
    unfinished = [e for e in events if not e.get('finished')]
    if unfinished:
        return min(unfinished, key=lambda e: e['id'])['id']
    return events[-1]['id']


def get_deadline(events, gw):
    for event in events:
        if event['id'] == gw:
            return event.get('deadline_time', 'Unknown')
    return 'Unknown'


def build_team_lookup(teams):
    return {
        t['id']: {'name': t['name'], 'short_name': t['short_name']}
        for t in teams
    }


def build_fixture_lookup(fixtures, team_lookup):
    lookup = {}
    for fix in fixtures:
        h_id = fix['team_h']
        a_id = fix['team_a']
        h_fdr = safe_int(fix.get('team_h_difficulty'), 3)
        a_fdr = safe_int(fix.get('team_a_difficulty'), 3)
        ko = fix.get('kickoff_time', '')

        h_name = team_lookup.get(h_id, {}).get('short_name', f'T{h_id}')
        a_name = team_lookup.get(a_id, {}).get('short_name', f'T{a_id}')

        if h_id not in lookup:
            lookup[h_id] = []
        lookup[h_id].append({'opponent': a_name, 'home': True, 'fdr': h_fdr, 'kickoff_time': ko})

        if a_id not in lookup:
            lookup[a_id] = []
        lookup[a_id].append({'opponent': h_name, 'home': False, 'fdr': a_fdr, 'kickoff_time': ko})

    return lookup


def get_player_fixture_info(player, fixture_lookup):
    team_id = player.get('team')
    fixtures = fixture_lookup.get(team_id, [])
    if not fixtures:
        return {'primary_fdr': 3, 'fixtures_str': 'BGW', 'is_dgw': False, 'has_fixture': False}

    primary = fixtures[0]
    parts = []
    for f in fixtures:
        venue = 'H' if f['home'] else 'A'
        parts.append(f"{f['opponent']}({venue})")

    return {
        'primary_fdr': primary['fdr'],
        'fixtures_str': ' | '.join(parts),
        'is_dgw': len(fixtures) > 1,
        'has_fixture': True,
    }


FDR_SCORE_MAP = {1: 100, 2: 100, 3: 70, 4: 40, 5: 10}


def get_top_captaincy_options(players, fixture_lookup, team_lookup):
    premium = [
        p for p in players
        if safe_int(p.get('now_cost')) >= 80 and safe_int(p.get('minutes')) > 450
    ]
    if not premium:
        return []

    forms = [safe_float(p.get('form')) for p in premium]
    xgis = [xgi_per_90(p) for p in premium]
    transfers = [safe_int(p.get('transfers_in_event')) - safe_int(p.get('transfers_out_event'))
                 for p in premium]

    results = []
    for i, p in enumerate(premium):
        fix_info = get_player_fixture_info(p, fixture_lookup)
        fix_score = FDR_SCORE_MAP.get(fix_info['primary_fdr'], 50)

        form_score = normalize(forms[i], forms)
        xgi_score = normalize(xgis[i], xgis)

        min_t = min(transfers)
        shifted = [t - min_t for t in transfers]
        momentum_score = normalize(shifted[i], shifted)

        captain_score = (
            form_score * 0.35 +
            fix_score * 0.30 +
            xgi_score * 0.20 +
            momentum_score * 0.15
        )

        own_pct = safe_float(p.get('selected_by_percent'))
        if own_pct >= 50:
            own_label = 'PROTECTIVE'
        elif own_pct >= 25:
            own_label = 'CONTESTED'
        elif own_pct >= 10:
            own_label = 'SEMI-DIFFERENTIAL'
        else:
            own_label = 'DIFFERENTIAL'

        results.append({
            'id': p['id'],
            'name': p.get('web_name', ''),
            'team': team_lookup.get(p.get('team'), {}).get('short_name', ''),
            'cost': safe_int(p.get('now_cost')) / 10,
            'form': safe_float(p.get('form')),
            'ownership': own_pct,
            'ownership_label': own_label,
            'captain_score': round(captain_score, 1),
            'form_score': round(form_score, 1),
            'fixture_score': round(fix_score, 1),
            'xgi_score': round(xgi_score, 1),
            'momentum_score': round(momentum_score, 1),
            'xgi_per_90': round(xgi_per_90(p), 3),
            'net_transfers': transfers[i],
            **fix_info,
        })

    results.sort(key=lambda x: x['captain_score'], reverse=True)
    top = results[:5]

    try:
        from services.player_probability import get_all_distributions
        dists = get_all_distributions()
        if dists:
            for c in top:
                dist = dists.get(c['id'])
                c['p_10plus'] = dist['p_10plus'] if dist else None
                c['consistency'] = dist['consistency'] if dist else None
    except Exception:
        logger.warning("probability enrichment failed for captain candidates", exc_info=True)
        for c in top:
            c.setdefault('p_10plus', None)
            c.setdefault('consistency', None)

    return top


def get_most_transferred_in(players, fixture_lookup):
    enriched = []
    for p in players:
        fix_info = get_player_fixture_info(p, fixture_lookup)
        enriched.append({
            'id': p['id'],
            'name': p.get('web_name', ''),
            'cost': safe_int(p.get('now_cost')) / 10,
            'transfers_in': safe_int(p.get('transfers_in_event')),
            'ownership': safe_float(p.get('selected_by_percent')),
            'form': safe_float(p.get('form')),
            **fix_info,
        })
    enriched.sort(key=lambda x: x['transfers_in'], reverse=True)
    return enriched[:10]


def get_most_transferred_out(players, fixture_lookup):
    enriched = []
    for p in players:
        fix_info = get_player_fixture_info(p, fixture_lookup)
        enriched.append({
            'id': p['id'],
            'name': p.get('web_name', ''),
            'cost': safe_int(p.get('now_cost')) / 10,
            'transfers_out': safe_int(p.get('transfers_out_event')),
            'ownership': safe_float(p.get('selected_by_percent')),
            'form': safe_float(p.get('form')),
            **fix_info,
        })
    enriched.sort(key=lambda x: x['transfers_out'], reverse=True)
    return enriched[:10]


def get_differentials(players, fixture_lookup):
    enriched = []
    for p in players:
        own = safe_float(p.get('selected_by_percent'))
        form = safe_float(p.get('form'))
        mins = safe_int(p.get('minutes'))
        if own < 10 and form > 5.0 and mins > 600:
            fix_info = get_player_fixture_info(p, fixture_lookup)
            enriched.append({
                'id': p['id'],
                'name': p.get('web_name', ''),
                'cost': safe_int(p.get('now_cost')) / 10,
                'form': form,
                'ownership': own,
                'minutes': mins,
                'xgi_per_90': round(xgi_per_90(p), 3),
                **fix_info,
            })
    enriched.sort(key=lambda x: x['form'], reverse=True)
    return enriched[:10]


def detect_kneejerk_sells(players, fixture_lookup):
    sorted_out = sorted(players, key=lambda p: safe_int(p.get('transfers_out_event')), reverse=True)[:20]
    sorted_in = sorted(players, key=lambda p: safe_int(p.get('transfers_in_event')), reverse=True)[:20]

    kneejerk_sells = []
    for p in sorted_out:
        fix_info = get_player_fixture_info(p, fixture_lookup)
        form = safe_float(p.get('form'))
        fdr = fix_info['primary_fdr']
        xgi90 = xgi_per_90(p)
        is_kneejerk = form > 4.0 and fdr <= 3 and xgi90 > 0.2
        kneejerk_sells.append({
            'id': p['id'],
            'name': p.get('web_name', ''),
            'cost': safe_int(p.get('now_cost')) / 10,
            'transfers_out': safe_int(p.get('transfers_out_event')),
            'form': form,
            'xgi_per_90': round(xgi90, 3),
            'is_kneejerk': is_kneejerk,
            **fix_info,
        })

    bandwagon_buys = []
    for p in sorted_in:
        fix_info = get_player_fixture_info(p, fixture_lookup)
        event_pts = safe_int(p.get('event_points'))
        fdr = fix_info['primary_fdr']
        is_bandwagon = event_pts > 10 and fdr >= 4
        bandwagon_buys.append({
            'id': p['id'],
            'name': p.get('web_name', ''),
            'cost': safe_int(p.get('now_cost')) / 10,
            'transfers_in': safe_int(p.get('transfers_in_event')),
            'event_points': event_pts,
            'is_bandwagon': is_bandwagon,
            **fix_info,
        })

    return kneejerk_sells, bandwagon_buys


def full_name(player):
    """Bridge a bootstrap element to its player_gameweek_stats key.

    player_gameweek_stats is keyed by "First Second" (e.g. "David Brooks"),
    the same convention services/captain_score.py uses.
    """
    return f"{player.get('first_name', '')} {player.get('second_name', '')}".strip()


def get_start_split(season, upto_gw, window=MISPRICE_RECENT_WINDOW):
    """Per-player start-only output for the mispricing flag, from the DB.

    Returns a dict keyed by full player_name with season-to-date (gw < upto_gw)
    start-only minutes/xGI and a recent start count over the last `window`
    completed gameweeks. Returns None if the DB is unavailable so callers can
    fall back to the legacy blended ranking rather than crash.
    """
    try:
        from services.db import execute as db_execute
    except Exception as e:  # pragma: no cover - import/env guard
        logger.warning("[mispricing] DB unavailable, cannot load start split: %s", e)
        return None

    lo = upto_gw - window  # window is [upto_gw-window, upto_gw-1]
    try:
        rows = db_execute(
            """
            SELECT player_name,
                   COALESCE(SUM(minutes) FILTER (WHERE starts), 0) AS start_min,
                   COALESCE(SUM(expected_goal_involvements) FILTER (WHERE starts), 0) AS start_xgi,
                   COUNT(*) FILTER (WHERE starts AND gameweek >= %(lo)s AND gameweek < %(gw)s) AS starts_recent
            FROM player_gameweek_stats
            WHERE season = %(season)s AND gameweek < %(gw)s
            GROUP BY player_name
            """,
            {'season': season, 'gw': upto_gw, 'lo': lo},
        )
    except Exception as e:
        logger.warning("[mispricing] start-split query failed: %s", e)
        return None

    split = {}
    for r in rows:
        start_min = safe_float(r['start_min'])
        split[r['player_name']] = {
            'start_min': start_min,
            'start_xgi_per_90': (safe_float(r['start_xgi']) / start_min * 90) if start_min else 0.0,
            'start_share': safe_int(r['starts_recent']) / window,
        }
    return split


def get_mispricing_candidates(players, fixture_lookup, gw=None, season=None):
    """Players ranked far higher by xGI/90 than by ownership.

    Ranks on start-only xGI/90 (gated by a recent start-share guard) so the flag
    surfaces undervalued *starters* rather than sub specialists whose blended
    per-90 is inflated by short cameos. Falls back to the legacy blended ranking
    (minutes > 500) when GW/season context or the DB is unavailable.
    """
    split = None
    if gw is not None:
        if season is None:
            try:
                from services.season import get_current_season
                season = get_current_season()
            except Exception as e:  # pragma: no cover - import/env guard
                logger.warning("[mispricing] could not resolve season: %s", e)
        if season is not None:
            split = get_start_split(season, gw)

    if split is None:
        logger.warning("[mispricing] falling back to legacy blended xGI/90 ranking")
        eligible = [p for p in players if safe_int(p.get('minutes')) > 500]
        xgi_metric = {p['id']: xgi_per_90(p) for p in eligible}
        method = 'blended_fallback'
    else:
        eligible = []
        xgi_metric = {}
        for p in players:
            s = split.get(full_name(p))
            if not s:
                continue
            if s['start_min'] >= MISPRICE_START_MIN and s['start_share'] >= MISPRICE_START_SHARE_MIN:
                eligible.append(p)
                xgi_metric[p['id']] = s['start_xgi_per_90']
        method = 'start_only'

    if not eligible:
        return []

    sorted_by_xgi = sorted(eligible, key=lambda p: xgi_metric[p['id']], reverse=True)
    xgi_rank_map = {p['id']: i + 1 for i, p in enumerate(sorted_by_xgi)}

    sorted_by_own = sorted(eligible, key=lambda p: safe_float(p.get('selected_by_percent')), reverse=True)
    own_rank_map = {p['id']: i + 1 for i, p in enumerate(sorted_by_own)}

    results = []
    for p in eligible:
        xgi_rank = xgi_rank_map[p['id']]
        own_rank = own_rank_map[p['id']]
        gap = own_rank - xgi_rank

        # Surface only genuinely high-output, under-owned players. Ranking is done
        # over the full eligible pool (so xgi_rank stays meaningful), but the
        # absolute floor filters out modest-rate names that clear the gap purely
        # on low ownership.
        if gap > MISPRICE_GAP_MIN and xgi_metric[p['id']] >= MISPRICE_MIN_XGI_PER_90:
            fix_info = get_player_fixture_info(p, fixture_lookup)
            results.append({
                'id': p['id'],
                'name': p.get('web_name', ''),
                'cost': safe_int(p.get('now_cost')) / 10,
                'ownership': safe_float(p.get('selected_by_percent')),
                'xgi_per_90': round(xgi_metric[p['id']], 3),
                'xgi_rank': xgi_rank,
                'own_rank': own_rank,
                'gap': gap,
                'method': method,
                'immediate_opportunity': fix_info['primary_fdr'] <= 3,
                **fix_info,
            })

    results.sort(key=lambda x: x['gap'], reverse=True)
    return results[:10]


def get_fixture_analysis(fixtures, team_lookup):
    standout, avoid, all_fixes = [], [], []

    for fix in fixtures:
        h_id = fix['team_h']
        a_id = fix['team_a']
        h_fdr = safe_int(fix.get('team_h_difficulty'), 3)
        a_fdr = safe_int(fix.get('team_a_difficulty'), 3)
        h_name = team_lookup.get(h_id, {}).get('short_name', f'T{h_id}')
        a_name = team_lookup.get(a_id, {}).get('short_name', f'T{a_id}')
        ko = fix.get('kickoff_time', '')

        entry = {
            'home_team': h_name,
            'away_team': a_name,
            'home_fdr': h_fdr,
            'away_fdr': a_fdr,
            'kickoff_time': ko,
        }
        all_fixes.append(entry)

        if h_fdr <= 2 or a_fdr <= 2:
            standout.append(entry)
        if h_fdr >= 4 and a_fdr >= 4:
            avoid.append(entry)

    return {'standout': standout, 'avoid': avoid, 'all': all_fixes}


def build_captain_results(pre_data, live_elements):
    live_map = {e['id']: e for e in live_elements}
    results = []
    for c in pre_data.get('captain_candidates', []):
        pid = c['id']
        live = live_map.get(pid, {})
        stats = live.get('stats', {})
        pts = safe_int(stats.get('total_points'))
        score = c['captain_score']

        if score >= 60 and pts >= 6:
            verdict = 'Good Decision + Good Outcome'
        elif score >= 60 and pts < 6:
            verdict = 'Good Decision + Bad Outcome'
        elif score < 60 and pts >= 6:
            verdict = 'Bad Decision + Good Outcome'
        else:
            verdict = 'Bad Decision + Bad Outcome'

        results.append({**c, 'actual_points': pts, 'verdict': verdict})
    return results


def build_kneejerk_results(pre_data, live_elements):
    live_map = {e['id']: e for e in live_elements}
    kj_sells = []
    for p in pre_data.get('kneejerk_sells', []):
        pid = p['id']
        live = live_map.get(pid, {})
        pts = safe_int(live.get('stats', {}).get('total_points'))
        kj_sells.append({**p, 'actual_points': pts})
    return {'kneejerk_sells': kj_sells}
