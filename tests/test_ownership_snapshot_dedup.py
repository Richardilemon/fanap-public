"""
Guard test: ownership_snapshots must be read one-row-per-player.

The table holds several cumulative captures per (season, gameweek, player),
one per snapshot_at (GW6 2026-27 had 7). A query that filters on gameweek and
reads rows as-is returns every capture, so players repeat (the Transfer Market
"Your Squad Breakdown" showed each name 7x) and LIMIT/top-N logic fills up with
duplicates (stored herd_metrics captains became "Haaland, Haaland, Haaland").

Every read must pick the latest capture, i.e. order by `snapshot_at DESC`
(typically `DISTINCT ON (player_id) ... ORDER BY player_id, snapshot_at DESC`).
If a query genuinely needs every capture, mark the SQL `snapshot-exempt`.

Static scan, no DB needed. f-strings are rebuilt whole (formatted parts become
`{}`) so a clause after `{placeholders}` is still seen with its FROM.
"""
import ast
import os
import re

from tests.test_season_scoping import PROJECT_ROOT, SCAN_DIRS


def _iter_sql_literals():
    """Yield (relpath, text) for every string literal, f-strings joined whole."""
    for d in SCAN_DIRS:
        for root, _, files in os.walk(os.path.join(PROJECT_ROOT, d)):
            for fn in files:
                if not fn.endswith('.py'):
                    continue
                path = os.path.join(root, fn)
                with open(path) as f:
                    try:
                        tree = ast.parse(f.read())
                    except SyntaxError:
                        continue
                rel = os.path.relpath(path, PROJECT_ROOT)
                in_fstring = set()
                for node in ast.walk(tree):
                    if isinstance(node, ast.JoinedStr):
                        parts = []
                        for v in node.values:
                            in_fstring.add(id(v))
                            parts.append(v.value if isinstance(v, ast.Constant) else '{}')
                        yield rel, ''.join(parts)
                for node in ast.walk(tree):
                    if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                            and id(node) not in in_fstring):
                        yield rel, node.value


_READS_TABLE = re.compile(r'\b(?:FROM|JOIN)\s+ownership_snapshots\b')
_LATEST = re.compile(r'snapshot_at\s+DESC', re.IGNORECASE)
_EXEMPT = re.compile(r'snapshot-exempt', re.IGNORECASE)


def test_ownership_snapshot_reads_take_latest_capture():
    violations = []
    for rel, sql in _iter_sql_literals():
        if not _READS_TABLE.search(sql):
            continue
        if _LATEST.search(sql) or _EXEMPT.search(sql):
            continue
        snippet = ' '.join(sql.split())[:140]
        violations.append(f"{rel}: {snippet!r}")

    assert not violations, (
        "ownership_snapshots read without picking the latest capture per player "
        "(rows repeat once a GW has several snapshots). Use DISTINCT ON (player_id) "
        "... ORDER BY player_id, snapshot_at DESC, or mark `snapshot-exempt`:\n  - "
        + "\n  - ".join(violations)
    )


def test_scan_finds_ownership_snapshot_queries():
    """Sanity: the scanner sees real queries (guards against a silent no-op)."""
    hits = sum(1 for _, sql in _iter_sql_literals() if _READS_TABLE.search(sql))
    assert hits >= 10, f"Expected to scan many ownership_snapshots reads, found {hits}"
