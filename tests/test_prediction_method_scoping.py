"""
Guard: every read of prediction_snapshots names prediction_method.

The table holds live 'ppg_x_fdr' rows and 'ppg_x_fdr_reconstructed' rows
(GW2-7 rebuilt after the fact). Reconstructed rows must never feed the public
Track Record or any live feature, so readers must pick a method explicitly.
INSERTs are exempt (they write the method). Opt out with `method-exempt`.
"""
import re

from tests.test_season_scoping import _iter_sql_literals

_READ = re.compile(r'\b(?:FROM|JOIN)\s+prediction_snapshots\b')


def test_prediction_snapshot_reads_name_a_method():
    violations = [
        f"{rel}: {' '.join(sql.split())[:120]!r}"
        for rel, sql in _iter_sql_literals()
        if _READ.search(sql)
        and 'prediction_method' not in sql
        and 'method-exempt' not in sql
    ]
    assert not violations, "Unfiltered prediction_snapshots reads:\n" + "\n".join(violations)
