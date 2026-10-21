"""
intel/pipeline.py — Main orchestrator for FPL intel pipeline.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

import requests

from intel.fetch import fetch_bootstrap_data, fetch_fixtures, fetch_live_gw_data
from intel.analyse import (
    get_current_gameweek,
    get_deadline,
    build_team_lookup,
    build_fixture_lookup,
    get_top_captaincy_options,
    get_most_transferred_in,
    get_most_transferred_out,
    get_differentials,
    detect_kneejerk_sells,
    get_mispricing_candidates,
    get_fixture_analysis,
    build_captain_results,
    build_kneejerk_results,
    safe_int,
    safe_float,
)
from intel.report import (
    generate_report,
    generate_postgw_report,
    build_tweet_summaries,
    generate_markdown_report,
)

DATA_DIR = "data"


def _ensure_data_dir():
    os.makedirs(DATA_DIR, exist_ok=True)


def save_pregw_snapshot(gw, data):
    """Store in the DB (the durable copy the scheduled jobs and web app read),
    plus a local file for manual CLI reports. The DB store refuses snapshots
    taken at/after the deadline (see intel.gw_tracking)."""
    from intel import gw_tracking
    from services.season import get_current_season
    gw_tracking.store_pregw(get_current_season(), gw, data)
    _ensure_data_dir()
    path = os.path.join(DATA_DIR, f"gw{gw}_pregw.json")
    with open(path, 'w') as f:
        json.dump(data, f, indent=2, default=str)
    return path


def load_pregw_snapshot(gw):
    from intel import gw_tracking
    from services.season import get_current_season
    stored = gw_tracking.load_pregw(get_current_season(), gw)
    if stored is not None:
        return stored
    path = os.path.join(DATA_DIR, f"gw{gw}_pregw.json")
    if not os.path.exists(path):
        print(f"ERROR: Pre-GW snapshot not found: {path}")
        print(f"       Run first: python weekly_fpl_intel.py --pre --gw {gw}")
        sys.exit(1)
    with open(path) as f:
        return json.load(f)


def save_postgw_snapshot(gw, data):
    _ensure_data_dir()
    path = os.path.join(DATA_DIR, f"gw{gw}_postgw.json")
    with open(path, 'w') as f:
        json.dump(data, f, indent=2, default=str)
    return path


def load_postgw_snapshot(gw):
    path = os.path.join(DATA_DIR, f"gw{gw}_postgw.json")
    if not os.path.exists(path):
        print(f"ERROR: Post-GW snapshot not found: {path}")
        print(f"       Run first: python weekly_fpl_intel.py --post --gw {gw}")
        sys.exit(1)
    with open(path) as f:
        return json.load(f)


def run_pre(gw_override=None, quiet=False):
    print("Fetching bootstrap data...", end=' ', flush=True)
    bootstrap = fetch_bootstrap_data()
    print("done")

    players = bootstrap['elements']
    teams = bootstrap['teams']
    events = bootstrap['events']

    gw = gw_override or get_current_gameweek(events)
    deadline = get_deadline(events, gw)

    print(f"Gameweek: {gw}  |  Deadline: {deadline}")
    print(f"Fetching GW{gw} fixtures...", end=' ', flush=True)
    fixtures = fetch_fixtures(gw)
    print("done")

    team_lookup = build_team_lookup(teams)
    fixture_lookup = build_fixture_lookup(fixtures, team_lookup)

    print("Analysing players...", end=' ', flush=True)
    captain_candidates = get_top_captaincy_options(players, fixture_lookup, team_lookup)
    transfers_in = get_most_transferred_in(players, fixture_lookup)
    transfers_out = get_most_transferred_out(players, fixture_lookup)
    differentials = get_differentials(players, fixture_lookup)
    kneejerk_sells, bandwagon_buys = detect_kneejerk_sells(players, fixture_lookup)
    mispricing = get_mispricing_candidates(players, fixture_lookup, gw=gw)
    fixture_analysis = get_fixture_analysis(fixtures, team_lookup)
    print("done")

    top50 = sorted(players, key=lambda p: safe_int(p.get('total_points')), reverse=True)[:50]
    top50_raw = [
        {
            'id': p['id'],
            'name': p.get('web_name'),
            'team': team_lookup.get(p.get('team'), {}).get('short_name'),
            'cost': safe_int(p.get('now_cost')) / 10,
            'total_points': safe_int(p.get('total_points')),
            'form': safe_float(p.get('form')),
            'ownership': safe_float(p.get('selected_by_percent')),
            'minutes': safe_int(p.get('minutes')),
        }
        for p in top50
    ]

    data = {
        'gameweek': gw,
        'deadline': deadline,
        'snapshot_taken': datetime.now(timezone.utc).isoformat(),
        'captain_candidates': captain_candidates,
        'transfers_in_top10': transfers_in,
        'transfers_out_top10': transfers_out,
        'kneejerk_sells': kneejerk_sells,
        'bandwagon_buys': bandwagon_buys,
        'mispricing_candidates': mispricing,
        'differentials': differentials,
        'fixtures': fixture_analysis,
        'top50_players_raw': top50_raw,
    }

    path = save_pregw_snapshot(gw, data)
    print(f"Snapshot saved: {path}")

    generate_report(data, quiet=quiet)
    return gw, data


def run_post(gw_override=None, quiet=False):
    if gw_override:
        gw = gw_override
    else:
        print("Fetching bootstrap to detect GW...", end=' ', flush=True)
        bootstrap = fetch_bootstrap_data()
        gw = get_current_gameweek(bootstrap['events'])
        print(f"GW {gw}")

    pre_data = load_pregw_snapshot(gw)
    print(f"Pre-GW snapshot loaded for GW{gw}")

    print(f"Fetching live GW{gw} data...", end=' ', flush=True)
    live_data = fetch_live_gw_data(gw)
    print("done")

    live_elements = live_data.get('elements', [])
    captain_results = build_captain_results(pre_data, live_elements)
    kneejerk_results = build_kneejerk_results(pre_data, live_elements)

    post_data = {
        'gameweek': gw,
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'captain_results': captain_results,
        'kneejerk_results': kneejerk_results,
        'mispricing_results': pre_data.get('mispricing_candidates', []),
        'tweet_summaries': [],
    }

    print(f"Generating AI tweets for GW{gw}...", end=' ', flush=True)
    try:
        from intel.tweet_agent import generate_tweets
        tweet_content = generate_tweets('post', post_data)
        post_data['tweet_summaries'] = tweet_content.get('single_tweets', [])
        post_data['tweet_content'] = tweet_content
        print("done")
    except Exception as e:
        print(f"skipped ({e})")

    path = save_postgw_snapshot(gw, post_data)
    print(f"Post-GW snapshot saved: {path}")

    # Persist to DB so the web app can serve it without needing the file
    print(f"Saving GW{gw} recap to DB...", end=' ', flush=True)
    try:
        import json as _json
        from services.db import execute_write as _db_write
        from scripts.utils.infer_season import infer_season as _infer_season
        _season = _infer_season()
        _db_write(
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
                _season,
                gw,
                post_data['generated_at'],
                _json.dumps(captain_results),
                _json.dumps(kneejerk_results.get('kneejerk_sells', [])),
                _json.dumps(post_data['mispricing_results']),
                _json.dumps(post_data['tweet_summaries']),
            )
        )
        print("done")
    except Exception as e:
        print(f"skipped ({e})")

    generate_postgw_report(pre_data, post_data, quiet=quiet)

    # Pre-compute per-user insights for the completed GW
    print(f"Computing GW{gw} insights for all users...", end=' ', flush=True)
    try:
        from services.db import execute as _db_execute
        from services.computed_insights import compute_for_user as _compute
        users = _db_execute("SELECT id FROM users ORDER BY id")
        ok = sum(1 for row in users if _try_compute(_compute, row['id'], gw))
        print(f"done ({ok}/{len(users)} users)")
    except Exception as e:
        print(f"skipped ({e})")

    return gw, pre_data, post_data


def _try_compute(fn, user_id, gw):
    try:
        fn(user_id, gw)
        return True
    except Exception:
        import logging
        logging.getLogger(__name__).warning(
            "insight compute %s failed for user %s GW %s",
            getattr(fn, '__name__', fn), user_id, gw, exc_info=True,
        )
        return False


def run_report(gw_override=None, quiet=False):
    if gw_override:
        gw = gw_override
    else:
        print("Fetching bootstrap to detect GW...", end=' ', flush=True)
        bootstrap = fetch_bootstrap_data()
        gw = get_current_gameweek(bootstrap['events'])
        print(f"GW {gw}")

    pre_data = load_pregw_snapshot(gw)

    post_path = os.path.join(DATA_DIR, f"gw{gw}_postgw.json")
    if os.path.exists(post_path):
        with open(post_path) as f:
            post_data = json.load(f)
        print(f"Post-GW snapshot loaded for GW{gw}")
    else:
        post_data = {}
        print(f"Note: No post-GW snapshot found for GW{gw}. Generating pre-GW report.")

    path = generate_markdown_report(gw, pre_data, post_data)
    print(f"Markdown report saved: {path}")

    if not quiet:
        print("\n--- Report Preview (first 30 lines) ---")
        with open(path) as f:
            for i, line in enumerate(f):
                if i >= 30:
                    print("  ...")
                    break
                print(line, end='')
        print()


def main():
    parser = argparse.ArgumentParser(
        description='weekly_fpl_intel.py — Standalone FPL Content Creation Tool',
    )
    parser.add_argument('--pre', action='store_true',
                        help='Fetch pre-GW snapshot and print report')
    parser.add_argument('--post', action='store_true',
                        help='Load pre snapshot, fetch live data, print post-GW report')
    parser.add_argument('--report', action='store_true',
                        help='Load both snapshots and generate markdown report')
    parser.add_argument('--gw', type=int, default=None,
                        help='Override GW number (auto-detected if omitted)')
    parser.add_argument('--quiet', action='store_true',
                        help='Skip terminal output, save JSON only')

    args = parser.parse_args()

    if not any([args.pre, args.post, args.report]):
        parser.print_help()
        sys.exit(0)

    _ensure_data_dir()

    if args.pre:
        run_pre(gw_override=args.gw, quiet=args.quiet)

    if args.post:
        run_post(gw_override=args.gw, quiet=args.quiet)

    if args.report:
        run_report(gw_override=args.gw, quiet=args.quiet)

    # Healthcheck ping on successful completion
    hc_url = os.getenv('INTEL_HEALTHCHECK_URL')
    if hc_url:
        try:
            requests.get(hc_url, timeout=5)
            print(f"Healthcheck pinged: {hc_url}")
        except Exception as _hc_err:
            print(f"Healthcheck ping failed: {_hc_err}")


if __name__ == '__main__':
    main()
