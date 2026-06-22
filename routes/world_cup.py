"""
/world-cup — public FPL Watch List acquisition page.

Bridges World Cup 2026 buzz to FPL 26/27 planning using data Fanap already has:
last season (2025-26) Premier League output for a curated set of PL players at
the tournament. No live World Cup data, no new collection.

IMPORTANT — numbers are rendered straight from the DB (player_gameweek_stats /
players), never hand-typed, so the page matches the product's "graded in public"
standard. Marketing copy should quote this page rather than inventing stats.

Deferred: GW1-6 fixture difficulty for 26/27. The FPL API has not rolled over to
26/27 yet (still serving 25/26), so those fixtures do not exist anywhere. The
fixtures column is intentionally omitted until they load — see _FIXTURES_SEASON.
"""
import logging
from flask import Blueprint, render_template, request

from services.db import execute

logger = logging.getLogger(__name__)

world_cup_bp = Blueprint('world_cup', __name__)

# Season whose stats we surface ("last season" relative to FPL 26/27 planning).
# Intentionally pinned, NOT the live season — this page is a curated 25-26
# snapshot, so it does not use services.season.get_current_season().
_STATS_SEASON = '2025-26'  # season-pinned
# Set to '2026-27' once 26/27 fixtures are loaded to enable the fixtures column.
_FIXTURES_SEASON = None

# Curated PL players at the World Cup. `match` is an unambiguous substring used
# to resolve the player against DB name fields (full names there are longer,
# e.g. "Igor Thiago Nascimento Rodrigues"). Editorial control is intentional.
WORLD_CUP_PL_PLAYERS = [
    # name, country, flag, wc_group, match
    ("Erling Haaland",   "Norway",   "🇳🇴", "I", "Haaland"),
    ("Martin Ødegaard",  "Norway",   "🇳🇴", "I", "Ødegaard"),
    ("Viktor Gyökeres",  "Sweden",   "🇸🇪", "F", "Gyökeres"),
    ("Florian Wirtz",    "Germany",  "🇩🇪", "E", "Wirtz"),
    ("Bruno Fernandes",  "Portugal", "🇵🇹", "K", "Bruno Borges"),
    ("Rayan Cherki",     "France",   "🇫🇷", "I", "Cherki"),
    ("William Saliba",   "France",   "🇫🇷", "I", "Saliba"),
    ("Igor Thiago",      "Brazil",   "🇧🇷", "C", "Igor Thiago"),
    ("Bukayo Saka",      "England",  "🏴", "L", "Saka"),
    ("Declan Rice",      "England",  "🏴", "L", "Rice"),
    ("Eberechi Eze",     "England",  "🏴", "L", "Eze"),
    ("Ollie Watkins",    "England",  "🏴", "L", "Watkins"),
    ("Anthony Gordon",   "England",  "🏴", "L", "Gordon"),
    ("Morgan Rogers",    "England",  "🏴", "L", "Rogers"),
]

_SORT_OPTIONS = {
    'points':  ('Last Season Pts', 'total_points'),
    'goals':   ('Goals',           'goals'),
    'xg':      ('xG',              'xg'),
    'price':   ('Price',          'price'),
}


def _load_season_stats() -> dict:
    """One query: aggregate 25-26 output per player_name -> dict keyed by name."""
    rows = execute(
        """
        SELECT player_name,
               SUM(goals_scored)               AS goals,
               SUM(assists)                    AS assists,
               ROUND(SUM(expected_goals)::numeric, 1) AS xg,
               SUM(total_points)               AS total_points,
               COUNT(*)                        AS appearances,
               MAX(value)                      AS price_tenths
        FROM player_gameweek_stats
        WHERE season = %s
        GROUP BY player_name
        """,
        (_STATS_SEASON,)
    )
    return {r['player_name']: r for r in rows}


def _load_player_meta() -> list:
    """Position + current price from the players roster (for resolution)."""
    return execute(
        "SELECT web_name, first_name, second_name, position, now_cost FROM players"
    )


def _resolve(match: str, stats: dict, meta: list) -> dict:
    """Match a curated player to their DB stats + roster row via `match`."""
    m = match.lower()
    stat = next((v for k, v in stats.items() if m in k.lower()), None)
    info = next(
        (p for p in meta
         if m in (p.get('web_name') or '').lower()
         or m in f"{p.get('first_name','')} {p.get('second_name','')}".lower()),
        None,
    )
    return stat, info


@world_cup_bp.route('/world-cup')
def world_cup():
    position_filter = request.args.get('position', 'All')
    nation_filter = request.args.get('nation', 'All')
    sort_key = request.args.get('sort', 'points')
    if sort_key not in _SORT_OPTIONS:
        sort_key = 'points'

    try:
        stats = _load_season_stats()
        meta = _load_player_meta()
    except Exception as e:
        logger.error(f"[WORLD_CUP] data load failed: {e}")
        return render_template('world_cup.html', players=[], error=True,
                               nations=[], positions=[], position_filter='All',
                               nation_filter='All', sort_key='points',
                               sort_options=_SORT_OPTIONS, stats_season=_STATS_SEASON,
                               has_fixtures=bool(_FIXTURES_SEASON), active_page='world_cup')

    players = []
    for name, country, flag, group, match in WORLD_CUP_PL_PLAYERS:
        stat, info = _resolve(match, stats, meta)
        if not stat:
            logger.warning(f"[WORLD_CUP] no 25-26 stats for {name} (match={match!r})")
            continue
        price_tenths = stat.get('price_tenths') or (info or {}).get('now_cost')
        apps = stat.get('appearances') or 0
        pts = stat.get('total_points') or 0
        players.append({
            'name': name,
            'country': country,
            'flag': flag,
            'group': group,
            'position': (info or {}).get('position') or '—',
            'goals': stat.get('goals') or 0,
            'assists': stat.get('assists') or 0,
            'xg': float(stat.get('xg') or 0),
            'total_points': pts,
            'ppg': round(pts / apps, 1) if apps else 0,
            'price': round((price_tenths or 0) / 10.0, 1),
        })

    if position_filter != 'All':
        players = [p for p in players if p['position'] == position_filter]
    if nation_filter != 'All':
        players = [p for p in players if p['country'] == nation_filter]

    _, sort_field = _SORT_OPTIONS[sort_key]
    players.sort(key=lambda p: p.get(sort_field, 0), reverse=True)

    nations = sorted({c for _, c, *_ in WORLD_CUP_PL_PLAYERS})
    positions = ['GKP', 'DEF', 'MID', 'FWD']

    return render_template(
        'world_cup.html',
        players=players, error=False,
        nations=nations, positions=positions,
        position_filter=position_filter, nation_filter=nation_filter,
        sort_key=sort_key, sort_options=_SORT_OPTIONS,
        stats_season=_STATS_SEASON, has_fixtures=bool(_FIXTURES_SEASON),
        active_page='world_cup',
    )
