"""Guard: season-sensitive helper scripts must not hardcode a season.

Companion to tests/test_fpl_api_parsers.py. These manual tools previously
pinned their season default (and, for penalty-takers, the SERP query and Claude
prompt) to a literal, so they silently kept operating on the prior season after
a rollover. They must derive season from infer_season() instead.
"""
import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
FILES = [
    REPO / "scripts" / "refresh_penalty_takers.py",
    REPO / "scripts" / "backfill_captain_score_log.py",
]

# Matches an assignment/default of a YYYY-YY literal (ignores docstrings/CLI
# examples, which have no quoted `= "..."` form).
_LITERAL = re.compile(r'''(?:DEFAULT_SEASON|default|season)\s*=\s*["']\d{4}-\d{2}["']''')


def test_no_hardcoded_season_default_or_assignment():
    for f in FILES:
        hits = _LITERAL.findall(f.read_text())
        assert not hits, f"{f.name} hardcodes a season default/assignment: {hits}"


def test_refresh_default_season_is_dynamic():
    import scripts.refresh_penalty_takers as rpt
    from scripts.utils.infer_season import infer_season
    assert rpt.DEFAULT_SEASON == infer_season()
