"""
scripts/new_signings_report.py — New signings FPL performance report for 2025/26.

Identifies players who joined their current club on or after 2025-06-01
(covers both summer 2025 and January 2026 windows) and ranks them by FPL output.

Usage:
    python scripts/new_signings_report.py
    python scripts/new_signings_report.py --window summer   # summer only (Jun-Aug 2025)
    python scripts/new_signings_report.py --window january  # January 2026 only
    python scripts/new_signings_report.py --min-minutes 500
    python scripts/new_signings_report.py --pos MID
"""
import argparse
import urllib.request
import json

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

SEASON_START = '2025-06-01'
SUMMER_CUTOFF = '2025-09-01'   # anything before this = summer window
JANUARY_START = '2026-01-01'

POS_MAP = {1: 'GK', 2: 'DEF', 3: 'MID', 4: 'FWD'}


def fetch_bootstrap():
    req = urllib.request.Request(
        'https://fantasy.premierleague.com/api/bootstrap-static/',
        headers={'User-Agent': 'Mozilla/5.0'},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def classify_window(join_date: str) -> str:
    if join_date < SUMMER_CUTOFF:
        return 'Summer'
    if join_date >= JANUARY_START:
        return 'January'
    return 'Summer'  # late summer/deadline day


def per90(value, minutes):
    return round(float(value) / minutes * 90, 2) if minutes >= 90 else None


def build_row(p, team_name):
    mins = p.get('minutes', 0) or 0
    xgi = float(p.get('expected_goal_involvements', 0) or 0)
    return {
        'name': p['web_name'],
        'team': team_name,
        'pos': POS_MAP[p['element_type']],
        'window': classify_window(p['team_join_date']),
        'join_date': p['team_join_date'],
        'price': p['now_cost'] / 10,
        'minutes': mins,
        'starts': p.get('starts', 0) or 0,
        'total_pts': p.get('total_points', 0) or 0,
        'goals': p.get('goals_scored', 0) or 0,
        'assists': p.get('assists', 0) or 0,
        'bonus': p.get('bonus', 0) or 0,
        'cs': p.get('clean_sheets', 0) or 0,
        'xgi': round(xgi, 2),
        'xgi_90': per90(xgi, mins),
        'pts_per_start': round(p['total_points'] / p['starts'], 1) if p.get('starts') else None,
        'selected_pct': float(p.get('selected_by_percent', 0) or 0),
    }


def print_table(rows, title, pos_filter=None):
    filtered = [r for r in rows if pos_filter is None or r['pos'] == pos_filter]
    if not filtered:
        return
    print(f'\n{"═" * 100}')
    print(f'  {title}')
    print(f'{"═" * 100}')
    header = f'{"Name":<18} {"Team":<18} {"Pos":<4} {"Window":<8} {"£":<5} {"Min":>5} {"Pts":>4} {"G":>3} {"A":>3} {"Bon":>4} {"xGI":>5} {"xGI/90":>7} {"Pts/Start":>9} {"Sel%":>5}'
    print(header)
    print('─' * 100)
    for r in filtered:
        xgi90 = f'{r["xgi_90"]:.2f}' if r['xgi_90'] is not None else '  —  '
        pts_start = f'{r["pts_per_start"]:.1f}' if r['pts_per_start'] is not None else '  —'
        print(
            f'{r["name"]:<18} {r["team"]:<18} {r["pos"]:<4} {r["window"]:<8} '
            f'£{r["price"]:<4.1f} {r["minutes"]:>5} {r["total_pts"]:>4} '
            f'{r["goals"]:>3} {r["assists"]:>3} {r["bonus"]:>4} '
            f'{r["xgi"]:>5.2f} {xgi90:>7} {pts_start:>9} {r["selected_pct"]:>5.1f}%'
        )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--window', choices=['summer', 'january', 'all'], default='all')
    parser.add_argument('--min-minutes', type=int, default=90)
    parser.add_argument('--pos', choices=['GK', 'DEF', 'MID', 'FWD'])
    parser.add_argument('--top', type=int, default=30, help='Top N per position group')
    args = parser.parse_args()

    print('Fetching FPL bootstrap...', end=' ', flush=True)
    data = fetch_bootstrap()
    teams = {t['id']: t['short_name'] for t in data['teams']}
    print('done')

    players = data['elements']

    # Filter to new signings this season
    new_signings = [
        p for p in players
        if p.get('team_join_date') and p['team_join_date'] >= SEASON_START and not p.get('removed')
    ]

    # Apply window filter
    if args.window == 'summer':
        new_signings = [p for p in new_signings if classify_window(p['team_join_date']) == 'Summer']
    elif args.window == 'january':
        new_signings = [p for p in new_signings if classify_window(p['team_join_date']) == 'January']

    # Apply min minutes filter
    new_signings = [p for p in new_signings if (p.get('minutes') or 0) >= args.min_minutes]

    rows = [build_row(p, teams[p['team']]) for p in new_signings]
    rows.sort(key=lambda r: r['total_pts'], reverse=True)

    label = {'summer': 'Summer 2025', 'january': 'January 2026', 'all': 'All 2025/26'}.get(args.window)
    print(f'\n  New Signings FPL Report — {label} | min {args.min_minutes} mins | {len(rows)} players')

    if args.pos:
        print_table(rows[:args.top], f'{args.pos} — Ranked by Total Points', pos_filter=args.pos)
    else:
        for pos in ['FWD', 'MID', 'DEF', 'GK']:
            pos_rows = [r for r in rows if r['pos'] == pos][:args.top]
            if pos_rows:
                print_table(pos_rows, f'{pos} — Ranked by Total Points')

    # Summary counts
    print(f'\n  Total: {len(rows)} new signings with ≥{args.min_minutes} mins')
    summer = sum(1 for r in rows if r['window'] == 'Summer')
    january = sum(1 for r in rows if r['window'] == 'January')
    print(f'  Summer: {summer}  |  January: {january}')


if __name__ == '__main__':
    main()
