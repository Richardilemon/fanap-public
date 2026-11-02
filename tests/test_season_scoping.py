"""
Guard test: season-scoped prediction tables must never be queried season-blind.

FPL recycles `player_id` every season, so a query that joins or filters one of
these tables on (gameweek, player_id) without also constraining `season` will
silently match the WRONG player once a second season exists in the DB.

This test statically scans the app's query paths, extracts every SQL string
literal, and asserts that any statement referencing a season-scoped table also
mentions `season`. It needs no DB connection.

If a query legitimately spans seasons, add a `season-exempt` marker inside the
SQL string (e.g. a `-- season-exempt` comment) to opt out explicitly.
"""
import ast
import os
import re

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Directories holding live query paths. One-off loaders / migrations are out
# of scope (scripts/migrations/*.sql is pure DDL and intentionally season-free).
SCAN_DIRS = ['routes', 'services', 'intel']

# Tables that carry a `season` column and recycle player_id across seasons.
SEASON_SCOPED_TABLES = [
    'prediction_snapshots',
    'prediction_accuracy',
    'captain_score_log',
    'gw_recap',
    'gw_pregw_snapshot',
    'report_cards',
    'model_scores',
]

# A string is "SQL touching the table" if it references the table after
# FROM/JOIN/INTO/UPDATE. Matches `FROM prediction_accuracy`, `JOIN gw_recap g`,
# `INSERT INTO gw_recap`, `UPDATE prediction_snapshots`, etc.
# Case-sensitive on purpose: real SQL here uses UPPERCASE keywords, so this
# skips prose docstrings like "...insert into prediction_snapshots".
_TABLE_REF = re.compile(
    r'\b(?:FROM|JOIN|INTO|UPDATE)\s+(' + '|'.join(SEASON_SCOPED_TABLES) + r')\b',
)
_EXEMPT = re.compile(r'season-exempt', re.IGNORECASE)


def _iter_sql_literals():
    """Yield (relpath, sql_string) for every string constant in SCAN_DIRS."""
    for d in SCAN_DIRS:
        base = os.path.join(PROJECT_ROOT, d)
        for root, _, files in os.walk(base):
            for fn in files:
                if not fn.endswith('.py'):
                    continue
                path = os.path.join(root, fn)
                with open(path, 'r') as f:
                    src = f.read()
                try:
                    tree = ast.parse(src)
                except SyntaxError:
                    continue
                rel = os.path.relpath(path, PROJECT_ROOT)
                for node in ast.walk(tree):
                    if isinstance(node, ast.Constant) and isinstance(node.value, str):
                        yield rel, node.value


def test_season_scoped_tables_are_never_queried_season_blind():
    violations = []
    for rel, sql in _iter_sql_literals():
        m = _TABLE_REF.search(sql)
        if not m:
            continue
        if _EXEMPT.search(sql):
            continue
        if re.search(r'\bseason\b', sql, re.IGNORECASE):
            continue
        snippet = ' '.join(sql.split())[:120]
        violations.append(f"{rel}: references `{m.group(1)}` without `season` -> {snippet!r}")

    assert not violations, (
        "Season-blind query on a season-scoped table (FPL recycles player_id "
        "across seasons). Add a `season` predicate, or mark the SQL "
        "`season-exempt` if it intentionally spans seasons:\n  - "
        + "\n  - ".join(violations)
    )


def test_scan_actually_finds_the_tables():
    """Sanity: the scanner sees real queries (guards against a silent no-op)."""
    hits = sum(1 for _, sql in _iter_sql_literals() if _TABLE_REF.search(sql))
    assert hits >= 5, f"Expected to scan several season-scoped queries, found {hits}"
