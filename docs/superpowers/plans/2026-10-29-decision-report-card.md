# Decision Report Card Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Grade any FPL Team ID's captain and transfers per gameweek in expected points (decisions vs luck), shown on a public page with a shareable PNG card.

**Architecture:** A pure grading module (`services/report_card.py`) does all the math with no I/O. A loader (`services/report_card_loader.py`) fetches public FPL data and frozen predictions, calls the grader, and caches final gameweeks in a new `report_cards` table. A feature-flagged blueprint (`routes/report_card.py`) serves the page and PNG. A one-off script rebuilds GW2–7 predictions behind a GW8 validation gate. A calibration script sets the letter cutoffs.

**Tech Stack:** Flask blueprints + Jinja (Tailwind classes from `base.html`), Postgres via `services/db.py` (`execute`, `execute_write`), psycopg2, `scripts/fpl_api_client.FPLAPIClient`, cairosvg via `services/share_cards.py`, pytest. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-10-29-decision-report-card-design.md`

## Global Constraints

- Season is part of every key and every join on `prediction_snapshots`, `report_cards` (FPL recycles `player_id`). `tests/test_season_scoping.py` must keep passing and must list `report_cards`.
- Every SQL read of `prediction_snapshots` in `routes/`, `services/`, `intel/` names `prediction_method`. Reconstructed rows (`'ppg_x_fdr_reconstructed'`) never reach Track Record / accuracy pages.
- Never fetch into the payload, store, or show the manager's real name (`player_first_name`, `player_last_name`). Team name only.
- `benchmark_xp(player) = predicted_points × (chance_of_playing / 100)`; NULL/missing chance → 100.
- Hits count toward decisions (process) only, never luck. Wildcard / Free Hit have no hit cost.
- GW1 is never graded.
- Cache only final gameweeks (`finished` and `data_checked`). Never write a partial result.
- Feature flag: env var `REPORT_CARD_ENABLED` (`1`/`true`/`yes`). Unset → every report-card route 404s and nothing links to them.
- Rate limit: `services.rate_limit.enforce('report_card_lookup', ip, [(20, 3600)])` on lookups that need FPL calls. Cached reads are not limited.
- Free, no account required.
- Copy: never claim fanap is the "only" tool doing anything (see positioning memory). Card URL text: `fanap.sbs/report-card`.
- No new dependencies (no scipy/numpy). Stats use the standard library (`statistics`).
- Run tests with `.venv/bin/python -m pytest <file> -q`. The full suite takes >2 minutes; run it once at the end of each task in the background, not per step.

## Three findings from code reading (not in the spec, handled here)

1. **Late live snapshots.** `prediction_feedback.py:448` notes the 2026-27 GW2 snapshot was captured *after* kickoff. The loader uses live `ppg_x_fdr` rows only when their earliest `created_at` is before that GW's deadline; otherwise it falls back to reconstructed rows.
2. **Unfiltered readers.** Five existing queries read `prediction_snapshots` without filtering `prediction_method` (`routes/recap.py:60`, `services/prediction_feedback.py:456` and `:521`, `services/decision_quality.py:81`, `intel/gw_tracking.py:176`). Once reconstructed rows coexist with live rows these would double-count or pick arbitrarily. Task 2 filters them and adds a guard test.
3. **Multipliers drift.** `score_predictions.py:89` recalibrates FDR / price-tier multipliers after every scored GW. A rebuild using today's multipliers would not reproduce GW8. The validation gate therefore uses the multipliers *inferred from the live GW8 rows*, and the GW2–7 backfill uses the multipliers that were in force then (season defaults unless `fdr_multipliers` / `price_tier_multipliers` had 2026-27 rows before GW8; Task 5 checks this). `snapshot_xp` takes the multiplier functions as parameters so both paths share one formula.

Also: summer-window transfers (deadline 1 Sept) mean a player's *current* club is wrong for GW2–3. The rebuild takes each player's club and FDR for a GW from their own `element-summary` history rows for that round, not from bootstrap.

## Review Focus

1. **A live snapshot captured after the deadline coexists with reconstructed rows** → the card uses the reconstructed rows and is marked reconstructed (test in Task 4: `test_late_live_snapshot_falls_back_to_reconstructed`).
2. **A Team ID that doesn't exist, or a non-numeric / absurd one** → friendly 404 page, never a 500 (tests in Task 7: `test_unknown_team_404`, `test_non_numeric_team_id_404`).
3. **A manager who joined mid-season** (`started_event` > 2) → earlier GWs show "not played", are cached, and don't call FPL (test in Task 4: `test_gameweeks_before_started_event_are_not_played`).
4. **A team name with HTML, emoji or 60+ characters** → escaped in the SVG and truncated on the card; escaped on the page by Jinja (test in Task 6: `test_team_name_escaped_and_truncated`).
5. **The captain has no prediction** (e.g. blank GW or form 0) → captain marked not graded, card still renders with transfers graded (test in Task 3: `test_captain_without_prediction_not_graded`).

---

## File Structure

| File | Status | Responsibility |
|---|---|---|
| `services/prediction_feedback.py` | Modify | Extract pure `snapshot_xp(...)`; capture writes `chance_of_playing`; filter `prediction_method` in readers |
| `scripts/migrations/add_report_cards.sql` | Create | `chance_of_playing` column + `report_cards` table |
| `sql/prediction_feedback_schema.sql` | Modify | Keep the reference schema in sync |
| `routes/recap.py`, `services/decision_quality.py`, `intel/gw_tracking.py` | Modify | Add `prediction_method = 'ppg_x_fdr'` filter |
| `services/report_card.py` | Create | Pure grading: `benchmark_xp`, `grade_gameweek`, `grade_letters`, cutoffs, version |
| `services/report_card_loader.py` | Create | FPL + DB I/O, xP source selection, caching |
| `scripts/reconstruct_predictions.py` | Create | GW8 validation gate + GW2–7 backfill |
| `services/share_cards.py` | Modify | `report_card_card` builder |
| `routes/report_card.py` | Create | Blueprint: lookup, page, PNG; flag + rate limit |
| `templates/report_card.html`, `templates/report_card_lookup.html` | Create | Page templates |
| `flask_app.py` | Modify | Register blueprint |
| `scripts/calibrate_report_card.py` | Create | Sample managers, set cutoffs, skill check |
| `docs/report_card_calibration.md` | Create (by Task 8 run) | Calibration record for `grading_version = 1` |
| `templates/landing.html`, `templates/gw_recap.html` | Modify | Flag-gated links (Task 9) |
| `tests/test_snapshot_xp.py`, `tests/test_prediction_method_scoping.py`, `tests/test_report_card.py`, `tests/test_report_card_loader.py`, `tests/test_reconstruct_predictions.py`, `tests/test_report_card_routes.py`, `tests/test_calibrate_report_card.py` | Create | Tests |
| `tests/test_share_cards.py`, `tests/test_season_scoping.py` | Modify | Extend |

The spec's component table put grading and loading in one file; this plan splits them so the pure math file has no imports from the DB or network.

---

### Task 1: Shared prediction formula, `chance_of_playing` capture, migration

**Files:**
- Modify: `services/prediction_feedback.py:176-279` (`capture_predictions_snapshot`)
- Create: `scripts/migrations/add_report_cards.sql`
- Modify: `sql/prediction_feedback_schema.sql:5-21`
- Test: `tests/test_snapshot_xp.py`

**Interfaces:**
- Produces: `services.prediction_feedback.snapshot_xp(form: float, price: float, fdrs: list[int], fdr_mult=_fdr_multiplier, price_mult=get_price_tier_multiplier) -> float | None` — returns the unrounded predicted total, or `None` when `form <= 0` or `fdrs` is empty.
- Produces: `prediction_snapshots.chance_of_playing SMALLINT NULL`; table `report_cards` (spec §4.1).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_snapshot_xp.py
"""snapshot_xp is the single formula shared by the live capture and the
GW2-7 reconstruction, so it is tested directly with fixed multipliers."""
from unittest.mock import MagicMock

import pytest

from services import prediction_feedback as pf

FDR = {2: 1.3, 3: 1.0, 4: 0.75}.get
FLAT = lambda price: 1.0


def test_single_fixture():
    assert pf.snapshot_xp(5.0, 7.5, [2], FDR, FLAT) == pytest.approx(6.5)


def test_price_tier_applies():
    assert pf.snapshot_xp(5.0, 12.0, [3], FDR, lambda p: 0.92) == pytest.approx(4.6)


def test_double_gameweek_fatigue():
    # sum = 5*1.3 + 5*0.75 = 10.25; scaled by (1 + 0.85) / 2
    assert pf.snapshot_xp(5.0, 7.5, [2, 4], FDR, FLAT) == pytest.approx(10.25 * 1.85 / 2)


@pytest.mark.parametrize('form,fdrs', [(0.0, [3]), (-1.0, [3]), (4.0, [])])
def test_no_prediction(form, fdrs):
    assert pf.snapshot_xp(form, 7.5, fdrs, FDR, FLAT) is None


def test_capture_writes_chance_of_playing(monkeypatch):
    bootstrap = {'elements': [
        {'id': 1, 'web_name': 'A', 'team': 1, 'element_type': 3, 'now_cost': 75,
         'form': '5.0', 'chance_of_playing_next_round': 75},
        {'id': 2, 'web_name': 'B', 'team': 2, 'element_type': 4, 'now_cost': 60,
         'form': '4.0', 'chance_of_playing_next_round': None},
    ]}
    client = MagicMock()
    client.get_bootstrap_static.return_value = bootstrap
    client.get_fixtures_by_gameweek.return_value = [
        {'team_h': 1, 'team_a': 2, 'team_h_difficulty': 2, 'team_a_difficulty': 4}]
    monkeypatch.setattr('scripts.fpl_api_client.FPLAPIClient', lambda: client)
    monkeypatch.setattr(pf, '_fdr_multiplier', FDR)
    monkeypatch.setattr(pf, 'get_price_tier_multiplier', FLAT)
    captured = {}
    monkeypatch.setattr(pf.psycopg2.extras, 'execute_values',
                        lambda cur, sql, rows: captured.update(sql=sql, rows=rows))
    svc = pf.PredictionFeedbackService.__new__(pf.PredictionFeedbackService)
    svc.get_connection = MagicMock()

    assert svc.capture_predictions_snapshot(9, '2026-27') == 2
    assert 'chance_of_playing' in captured['sql']
    by_id = {r[2]: r for r in captured['rows']}
    assert by_id[1][-1] == 75
    assert by_id[2][-1] is None
    assert by_id[1][5] == pytest.approx(6.5)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_snapshot_xp.py -q`
Expected: FAIL with `AttributeError: module 'services.prediction_feedback' has no attribute 'snapshot_xp'`

- [ ] **Step 3: Add `snapshot_xp` above `class PredictionFeedbackService`**

```python
def snapshot_xp(form: float, price: float, fdrs: List[int],
                fdr_mult=None, price_mult=None) -> Optional[float]:
    """The PPG x FDR x price-tier prediction for one player in one GW.

    Shared by the live pre-deadline capture and the GW2-7 reconstruction
    (scripts/reconstruct_predictions.py), which passes the multipliers that
    were in force at the time. Returns None when the model makes no
    prediction: form <= 0, or no fixture this GW.
    """
    if form <= 0 or not fdrs:
        return None
    fdr_mult = fdr_mult or _fdr_multiplier
    price_mult = price_mult or get_price_tier_multiplier
    pt = price_mult(price)
    total = sum(form * fdr_mult(fdr) * pt for fdr in fdrs)
    if len(fdrs) > 1:
        # DGW fatigue: scale the summed total rather than overwriting it
        games = len(fdrs)
        total *= (1 + (games - 1) * 0.85) / games
    return total
```

Defaults are resolved inside the body (not in the signature) so tests that monkeypatch `pf._fdr_multiplier` affect calls made without explicit multipliers.

- [ ] **Step 4: Rewrite the per-player loop in `capture_predictions_snapshot` to use it and write the chance**

Replace the loop body from `form = float(...)` through `rows.append((...))` with:

```python
        for player in players:
            form = float(player.get('form', 0) or 0)
            player_fixtures = team_fixtures.get(player.get('team'), [])
            price = float(player.get('now_cost', 0)) / 10.0
            predicted_total = snapshot_xp(form, price, player_fixtures)
            if predicted_total is None:
                continue

            position = POSITIONS_MAP.get(player.get('element_type'), '???')
            primary_fdr = player_fixtures[0]
            rows.append((
                season, gameweek, player['id'], player.get('web_name', ''),
                position, round(predicted_total, 2), form, price,
                primary_fdr, _fdr_multiplier(primary_fdr), len(player_fixtures) > 1,
                'ppg_x_fdr', player.get('chance_of_playing_next_round'),
            ))
```

And the INSERT:

```python
                """INSERT INTO prediction_snapshots
                   (season, gameweek, player_id, player_name, position,
                    predicted_points, form_value, price, next_fixture_fdr,
                    fdr_multiplier, is_dgw, prediction_method, chance_of_playing)
                   VALUES %s
                   ON CONFLICT (season, gameweek, player_id, prediction_method)
                   DO UPDATE SET
                     predicted_points = EXCLUDED.predicted_points,
                     form_value = EXCLUDED.form_value,
                     price = EXCLUDED.price,
                     next_fixture_fdr = EXCLUDED.next_fixture_fdr,
                     fdr_multiplier = EXCLUDED.fdr_multiplier,
                     is_dgw = EXCLUDED.is_dgw,
                     chance_of_playing = EXCLUDED.chance_of_playing,
                     created_at = NOW()
                """,
```

- [ ] **Step 5: Create the migration**

```sql
-- scripts/migrations/add_report_cards.sql
-- Decision report card (spec docs/superpowers/specs/2026-10-29-decision-report-card-design.md §4.1)

-- Deadline chance of playing; NULL = FPL reported no flag (treated as 100).
ALTER TABLE prediction_snapshots
    ADD COLUMN IF NOT EXISTS chance_of_playing SMALLINT NULL;

-- Cache of graded final gameweeks. Season is in the key: FPL reuses player_id.
CREATE TABLE IF NOT EXISTS report_cards (
    season           TEXT    NOT NULL,
    team_id          INTEGER NOT NULL,
    gameweek         INTEGER NOT NULL,
    grading_version  INTEGER NOT NULL,
    team_name        TEXT    NOT NULL,
    payload          JSONB   NOT NULL,
    reconstructed    BOOLEAN NOT NULL,
    computed_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (season, team_id, gameweek, grading_version)
);
```

Add `chance_of_playing SMALLINT,` after `prediction_method` in `sql/prediction_feedback_schema.sql`, and append the `report_cards` CREATE TABLE there too.

- [ ] **Step 6: Run tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_snapshot_xp.py tests/test_gw_tracking.py -q`
Expected: PASS

- [ ] **Step 7: Apply the migration** (needs the user's go-ahead: it writes to the production DB)

Run: `.venv/bin/python scripts/run_migrations.py scripts/migrations/add_report_cards.sql`
Expected: `Migration applied: scripts/migrations/add_report_cards.sql`. It must be applied before the next pre-deadline capture runs on Actions, or that capture's INSERT fails on the unknown column.

- [ ] **Step 8: Commit**

```bash
git add services/prediction_feedback.py scripts/migrations/add_report_cards.sql sql/prediction_feedback_schema.sql tests/test_snapshot_xp.py
git commit -m "Share the snapshot formula and capture chance of playing"
```

---

### Task 2: Keep reconstructed rows out of every existing reader

**Files:**
- Modify: `routes/recap.py:60-62`, `services/prediction_feedback.py:454-458` and `:520-523`, `services/decision_quality.py:79-83`, `intel/gw_tracking.py:176`
- Modify: `tests/test_season_scoping.py:26-32` (add `'report_cards'`)
- Test: `tests/test_prediction_method_scoping.py`

**Interfaces:**
- Produces: the rule "a SQL literal reading `prediction_snapshots` names `prediction_method`" (opt out with a `method-exempt` comment). Task 4's loader query must satisfy it.

- [ ] **Step 1: Write the failing guard test**

```python
# tests/test_prediction_method_scoping.py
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
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_prediction_method_scoping.py -q`
Expected: FAIL listing 5 violations (recap.py, prediction_feedback.py ×2, decision_quality.py, gw_tracking.py).

- [ ] **Step 3: Add the filter to each reader**

`routes/recap.py:60`:
```python
        "SELECT player_id, predicted_points FROM prediction_snapshots "
        "WHERE season = %s AND gameweek = %s AND player_id = ANY(%s) "
        "AND prediction_method = 'ppg_x_fdr'",
```

`services/prediction_feedback.py:454-458` (captured-late check):
```python
                    SELECT gameweek, MIN(created_at) AS captured_at
                    FROM prediction_snapshots
                    WHERE season = %s AND prediction_method = 'ppg_x_fdr'
                    GROUP BY gameweek
```

`services/prediction_feedback.py:521-523` (model comparison join):
```python
                JOIN prediction_snapshots ps
                  ON ps.gameweek = csl.gameweek AND ps.player_id = csl.player_id
                 AND ps.season = csl.season AND ps.prediction_method = 'ppg_x_fdr'
```

`services/decision_quality.py:79-83`:
```python
            SELECT player_id, form_value, next_fixture_fdr
            FROM prediction_snapshots
            WHERE season = %s AND gameweek = %s AND player_id = ANY(%s)
              AND prediction_method = 'ppg_x_fdr'
```

`intel/gw_tracking.py:176`:
```python
        "SELECT COUNT(*) AS n FROM prediction_snapshots "
        "WHERE season = %s AND gameweek = %s AND prediction_method = 'ppg_x_fdr'",
```

Add `'report_cards',` to `SEASON_SCOPED_TABLES` in `tests/test_season_scoping.py`.

- [ ] **Step 4: Run to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_prediction_method_scoping.py tests/test_season_scoping.py tests/test_gw_tracking.py tests/test_scorecard.py tests/test_accuracy_late_flag.py -q`
Expected: PASS. If a test asserts on exact SQL text, update its expected string to include the filter.

- [ ] **Step 5: Commit**

```bash
git add routes/recap.py services/prediction_feedback.py services/decision_quality.py intel/gw_tracking.py tests/test_prediction_method_scoping.py tests/test_season_scoping.py
git commit -m "Filter prediction_snapshots reads by method; guard test"
```

---

### Task 3: Pure grading (`services/report_card.py`)

**Files:**
- Create: `services/report_card.py`
- Test: `tests/test_report_card.py`

**Interfaces:**
- Produces:
  - `GRADING_VERSION: int` (0 until Task 8 calibrates; then 1)
  - `CUTOFFS: dict[str, list[tuple[str, float]]]` — keys `'decisions'`, `'luck'`; each a descending list of `(letter, min_value)`; below the last → `'F'`
  - `benchmark_xp(element: int, xp: dict[int, float], chance: dict[int, int]) -> float | None`
  - `grade_gameweek(picks, transfers, chip, hit_cost, xp, chance, actual, minutes) -> dict` (shape below)
  - `grade_letters(result: dict, cutoffs: dict = CUTOFFS) -> dict` → `{'decisions': str, 'luck': str, 'verdict': str}`
- Note: the spec's signature gains `minutes: dict[int, int]`. FPL's picks endpoint does not reliably say whether the captain played; zero minutes is FPL's own rule for passing the armband to the vice.

Result shape (all floats rounded to 2 dp):

```python
{
  'chip': str | None,
  'captain': None | {          # None = captain not graded
      'element': int, 'benchmark_xp': float,
      'best_element': int, 'best_xp': float,   # fanap's pick (XI max benchmark)
      'gap': float,                             # <= 0
      'armband_element': int | None,            # None if neither C nor VC played
      'armband_actual': int, 'luck': float, 'extra': int,
  },
  'transfers': [ {'element_in': int, 'element_out': int, 'graded': bool,
                  'process': float | None, 'luck': float | None, 'actual_diff': int} ],
  'hit_cost': int,             # 0 under wildcard / freehit
  'decisions_xp': float,
  'luck_pts': float,
  'not_graded': int,           # count of ungraded transfers (+1 if captain ungraded)
}
```

Rules fixed here (spec §2 plus decisions the spec left open):
- XI = picks with `position <= 11`.
- XI players *other than the captain* with no prediction count as 0 xP when finding the best option (the model predicted nothing for them).
- The captain with no prediction → `captain: None`, contributes 0 to both totals, counts in `not_graded`.
- `actual` / `minutes` missing for a player → 0.
- Ties for best option → lowest `position`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_report_card.py
import pytest

from services.report_card import (CUTOFFS, benchmark_xp, grade_gameweek,
                                  grade_letters)


def picks(captain=1, vice=2, n=15):
    return [{'element': i, 'position': i, 'is_captain': i == captain,
             'is_vice_captain': i == vice, 'multiplier': 2 if i == captain else 1}
            for i in range(1, n + 1)]


XP = {1: 6.0, 2: 8.0, 3: 4.0, 12: 9.0}          # 12 is on the bench
PLAYED = {i: 90 for i in range(1, 16)}


def grade(**kw):
    args = dict(picks=picks(), transfers=[], chip=None, hit_cost=0, xp=XP,
                chance={}, actual={1: 2, 2: 10}, minutes=PLAYED)
    args.update(kw)
    return grade_gameweek(**args)


def test_benchmark_applies_chance_and_defaults_to_100():
    assert benchmark_xp(1, {1: 8.0}, {1: 75}) == pytest.approx(6.0)
    assert benchmark_xp(1, {1: 8.0}, {}) == pytest.approx(8.0)
    assert benchmark_xp(9, {1: 8.0}, {}) is None


def test_captain_not_best_bench_ignored():
    c = grade()['captain']
    assert c['best_element'] == 2 and c['best_xp'] == 8.0     # not bench 12
    assert c['gap'] == pytest.approx(-2.0)
    assert c['luck'] == pytest.approx(2 - 6.0)


def test_captain_is_best():
    r = grade(picks=picks(captain=2, vice=1), actual={2: 10})
    assert r['captain']['gap'] == 0
    assert r['captain']['luck'] == pytest.approx(2.0)
    assert r['decisions_xp'] == 0


def test_doubtful_best_option_is_discounted():
    r = grade(chance={2: 50})                                 # 8.0 -> 4.0
    assert r['captain']['best_element'] == 1
    assert r['captain']['gap'] == 0


def test_vice_promotion():
    r = grade(minutes={**PLAYED, 1: 0})
    c = r['captain']
    assert c['element'] == 1 and c['gap'] == pytest.approx(-2.0)
    assert c['armband_element'] == 2 and c['armband_actual'] == 10
    assert c['luck'] == pytest.approx(10 - 6.0)


def test_neither_captain_nor_vice_played():
    c = grade(minutes={**PLAYED, 1: 0, 2: 0})['captain']
    assert c['armband_element'] is None and c['armband_actual'] == 0
    assert c['luck'] == pytest.approx(-6.0)


def test_triple_captain_doubles_extra():
    c = grade(chip='3xc')['captain']
    assert c['extra'] == 2
    assert c['gap'] == pytest.approx(-4.0)
    assert c['luck'] == pytest.approx(2 * (2 - 6.0))


def test_captain_without_prediction_not_graded():
    r = grade(picks=picks(captain=5, vice=2),
              transfers=[{'element_in': 2, 'element_out': 99}], xp={**XP, 99: 3.0})
    assert r['captain'] is None
    assert r['not_graded'] == 1
    assert r['decisions_xp'] == pytest.approx(5.0)            # transfer still graded


def test_transfer_process_luck_and_hits():
    r = grade(picks=picks(captain=2), actual={2: 10, 3: 1, 50: 7},
              transfers=[{'element_in': 3, 'element_out': 50}],
              xp={**XP, 50: 5.0}, hit_cost=4)
    t = r['transfers'][0]
    assert t['graded'] and t['process'] == pytest.approx(-1.0)
    assert t['actual_diff'] == -6
    assert t['luck'] == pytest.approx(-5.0)
    assert r['decisions_xp'] == pytest.approx(-1.0 - 4)
    assert r['luck_pts'] == pytest.approx(2.0 - 5.0)          # captain luck + transfer luck


@pytest.mark.parametrize('chip', ['wildcard', 'freehit'])
def test_wildcard_and_free_hit_have_no_hit_cost(chip):
    r = grade(picks=picks(captain=2), chip=chip, hit_cost=8,
              transfers=[{'element_in': 3, 'element_out': 50}], xp={**XP, 50: 5.0})
    assert r['hit_cost'] == 0
    assert r['decisions_xp'] == pytest.approx(-1.0)


def test_transfer_missing_prediction_not_graded():
    r = grade(picks=picks(captain=2), transfers=[{'element_in': 77, 'element_out': 3}])
    t = r['transfers'][0]
    assert not t['graded'] and t['process'] is None and t['luck'] is None
    assert r['not_graded'] == 1 and r['decisions_xp'] == 0


def test_no_transfers():
    r = grade(picks=picks(captain=2))
    assert r['transfers'] == [] and r['not_graded'] == 0


def test_double_and_blank_gameweek_use_totals():
    # DGW: xp and actual are already per-GW totals; blank: missing actual -> 0
    r = grade(picks=picks(captain=2), actual={2: 21},
              transfers=[{'element_in': 3, 'element_out': 50}], xp={**XP, 50: 5.0})
    assert r['captain']['luck'] == pytest.approx(21 - 8.0)
    assert r['transfers'][0]['actual_diff'] == 0


def test_letters_and_verdict():
    cut = {'decisions': [('A+', 3), ('A', 1), ('B', 0), ('C', -1), ('D', -3)],
           'luck': [('A+', 10), ('A', 5), ('B', 1), ('C', -1), ('D', -5)]}
    good = grade_letters({'decisions_xp': 2.0, 'luck_pts': -6.0}, cut)
    assert good == {'decisions': 'A', 'luck': 'F', 'verdict': 'Good calls, bad luck'}
    bad = grade_letters({'decisions_xp': -4.0, 'luck_pts': 12.0}, cut)
    assert bad['decisions'] == 'F' and bad['verdict'] == 'Poor calls, bailed out by luck'
    assert grade_letters({'decisions_xp': -0.5, 'luck_pts': 0}, cut)['verdict'] == 'Fair calls, neutral luck'


def test_default_cutoffs_are_well_formed():
    for key in ('decisions', 'luck'):
        values = [v for _, v in CUTOFFS[key]]
        assert values == sorted(values, reverse=True)
        assert [l for l, _ in CUTOFFS[key]] == ['A+', 'A', 'B', 'C', 'D']
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_report_card.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'services.report_card'`

- [ ] **Step 3: Implement**

```python
# services/report_card.py
"""
Decision report card: pure grading math (spec §2). No DB, no network.

Everything is measured in expected points (xP): fanap's frozen pre-deadline
prediction, discounted by the deadline chance of playing. Decisions = how much
xP the manager's calls gained or gave up at the deadline. Luck = what actually
happened minus what was expected.
"""
from typing import Dict, List, Optional

# Bump when the math or the cutoffs change; cached cards are keyed by it.
# 0 = provisional cutoffs, before calibration (Task 8 sets 1).
GRADING_VERSION = 0

# (letter, minimum value), descending. Below the last entry -> 'F'.
CUTOFFS = {
    'decisions': [('A+', 3.0), ('A', 1.5), ('B', 0.0), ('C', -1.5), ('D', -4.0)],
    'luck':      [('A+', 12.0), ('A', 6.0), ('B', 1.0), ('C', -3.0), ('D', -8.0)],
}

_NO_HIT_CHIPS = {'wildcard', 'freehit'}
_GOOD, _BAD = {'A+', 'A', 'B'}, {'D', 'F'}


def benchmark_xp(element: int, xp: Dict[int, float], chance: Dict[int, int]) -> Optional[float]:
    if element not in xp:
        return None
    pct = chance.get(element)
    return float(xp[element]) * (100 if pct is None else pct) / 100


def _r(v):
    return None if v is None else round(v, 2)


def _grade_captain(picks, chip, xp, chance, actual, minutes) -> Optional[dict]:
    xi = sorted((p for p in picks if p['position'] <= 11), key=lambda p: p['position'])
    cap = next((p for p in xi if p.get('is_captain')), None)
    if cap is None:
        return None
    cap_xp = benchmark_xp(cap['element'], xp, chance)
    if cap_xp is None:
        return None
    extra = 2 if chip == '3xc' else 1

    best_el, best_xp = cap['element'], cap_xp
    for p in xi:
        b = benchmark_xp(p['element'], xp, chance) or 0.0
        if b > best_xp:
            best_el, best_xp = p['element'], b

    vice = next((p for p in xi if p.get('is_vice_captain')), None)
    if minutes.get(cap['element'], 0) > 0:
        armband = cap['element']
    elif vice and minutes.get(vice['element'], 0) > 0:
        armband = vice['element']
    else:
        armband = None
    armband_actual = actual.get(armband, 0) if armband else 0

    return {
        'element': cap['element'], 'benchmark_xp': _r(cap_xp),
        'best_element': best_el, 'best_xp': _r(best_xp),
        'gap': _r(extra * (cap_xp - best_xp)),
        'armband_element': armband, 'armband_actual': armband_actual,
        'luck': _r(extra * (armband_actual - cap_xp)), 'extra': extra,
    }


def _grade_transfer(t, xp, chance, actual) -> dict:
    b_in = benchmark_xp(t['element_in'], xp, chance)
    b_out = benchmark_xp(t['element_out'], xp, chance)
    actual_diff = actual.get(t['element_in'], 0) - actual.get(t['element_out'], 0)
    graded = b_in is not None and b_out is not None
    process = b_in - b_out if graded else None
    return {
        'element_in': t['element_in'], 'element_out': t['element_out'],
        'graded': graded, 'process': _r(process),
        'luck': _r(actual_diff - process) if graded else None,
        'actual_diff': actual_diff,
    }


def grade_gameweek(picks: List[dict], transfers: List[dict], chip: Optional[str],
                   hit_cost: int, xp: Dict[int, float], chance: Dict[int, int],
                   actual: Dict[int, int], minutes: Dict[int, int]) -> dict:
    captain = _grade_captain(picks, chip, xp, chance, actual, minutes)
    graded = [_grade_transfer(t, xp, chance, actual) for t in transfers]
    hits = 0 if chip in _NO_HIT_CHIPS else int(hit_cost or 0)

    decisions = (captain['gap'] if captain else 0.0) - hits
    luck = captain['luck'] if captain else 0.0
    for t in graded:
        if t['graded']:
            decisions += t['process']
            luck += t['luck']

    return {
        'chip': chip, 'captain': captain, 'transfers': graded, 'hit_cost': hits,
        'decisions_xp': _r(decisions), 'luck_pts': _r(luck),
        'not_graded': sum(not t['graded'] for t in graded) + (captain is None),
    }


def _letter(value: float, scale) -> str:
    for letter, minimum in scale:
        if value >= minimum:
            return letter
    return 'F'


def grade_letters(result: dict, cutoffs: dict = CUTOFFS) -> dict:
    d = _letter(result['decisions_xp'], cutoffs['decisions'])
    l = _letter(result['luck_pts'], cutoffs['luck'])
    calls = 'Good calls' if d in _GOOD else 'Poor calls' if d in _BAD else 'Fair calls'
    if calls == 'Poor calls' and l in _GOOD:
        fortune = 'bailed out by luck'
    else:
        fortune = 'good luck' if l in _GOOD else 'bad luck' if l in _BAD else 'neutral luck'
    return {'decisions': d, 'luck': l, 'verdict': f'{calls}, {fortune}'}
```

- [ ] **Step 4: Run to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_report_card.py -q`
Expected: PASS (16 tests)

- [ ] **Step 5: Commit**

```bash
git add services/report_card.py tests/test_report_card.py
git commit -m "Add pure report card grading"
```

---

### Task 4: Loader and cache (`services/report_card_loader.py`)

**Files:**
- Create: `services/report_card_loader.py`
- Test: `tests/test_report_card_loader.py`

**Interfaces:**
- Consumes: `grade_gameweek`, `grade_letters`, `GRADING_VERSION` (Task 3); `services.db.execute`, `services.db.execute_write`; client methods `get_team_info(team_id)`, `get_team_transfers(team_id)`, `get_team_picks(team_id, gw)`, `get_gw_live(gw) -> {element_id: stats}`; `report_cards` table (Task 1).
- Produces:
  - exceptions `ReportCardError`, `TeamNotFound(ReportCardError)`, `FPLUnavailable(ReportCardError)`
  - `final_gameweeks(bootstrap: dict) -> list[int]` (finished + data_checked, id ≥ 2, ascending)
  - `deadlines(bootstrap: dict) -> dict[int, datetime]` (UTC-aware)
  - `load_xp(season: str, gw: int, deadline: datetime) -> tuple[dict, dict, bool] | None` → `(xp, chance, reconstructed)`
  - `cached_cards(team_id: int, season: str) -> dict[int, dict]` (gw → payload, current `GRADING_VERSION`)
  - `get_season_cards(team_id: int, season: str, bootstrap: dict, client) -> dict[int, dict]`

Payload per gameweek (what is cached and what the page/card read):

```python
{
  'gameweek': int, 'team_name': str,
  'status': 'graded' | 'not_played' | 'no_predictions',
  'reconstructed': bool,
  'result': dict | None,      # grade_gameweek output
  'letters': dict | None,     # grade_letters output
  'names': {str(element_id): web_name},   # JSON keys are strings
}
```

Caching: `graded` and `not_played` payloads are written; `no_predictions` is not (predictions may be backfilled later). All new payloads are written only after every gameweek computed successfully.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_report_card_loader.py
from datetime import datetime, timedelta, timezone

import pytest

from services import report_card_loader as L

DL = {g: datetime(2026, 8, 1, tzinfo=timezone.utc) + timedelta(days=7 * g) for g in range(1, 12)}
BOOT = {'events': [
    {'id': g, 'finished': g <= 9, 'data_checked': g <= 8,
     'deadline_time': DL[g].strftime('%Y-%m-%dT%H:%M:%SZ')} for g in range(1, 12)],
    'elements': [{'id': i, 'web_name': f'P{i}'} for i in range(1, 60)]}


class FakeClient:
    def __init__(self, started=1, fail_picks_gw=None):
        self.started, self.fail_picks_gw, self.calls = started, fail_picks_gw, []

    def get_team_info(self, team_id):
        self.calls.append('entry')
        return {'name': 'Lucky FC', 'started_event': self.started,
                'player_first_name': 'Real', 'player_last_name': 'Name'}

    def get_team_transfers(self, team_id):
        self.calls.append('transfers')
        return [{'event': 3, 'element_in': 3, 'element_out': 50}]

    def get_team_picks(self, team_id, gw):
        self.calls.append(f'picks{gw}')
        if gw == self.fail_picks_gw:
            return None
        return {'active_chip': None, 'entry_history': {'event_transfers_cost': 0},
                'picks': [{'element': i, 'position': i, 'is_captain': i == 2,
                           'is_vice_captain': i == 1, 'multiplier': 1} for i in range(1, 16)]}

    def get_gw_live(self, gw):
        self.calls.append(f'live{gw}')
        return {i: {'total_points': i % 7, 'minutes': 90} for i in range(1, 60)}


@pytest.fixture
def db(monkeypatch):
    store = {'cache': {}, 'writes': [], 'snap': {}}

    def execute(sql, params=None):
        if 'FROM report_cards' in sql:
            return [{'gameweek': g, 'payload': p} for g, p in store['cache'].items()]
        if 'FROM prediction_snapshots' in sql:
            return store['snap'].get(params[1], [])
        raise AssertionError(sql)

    monkeypatch.setattr(L, 'execute', execute)
    monkeypatch.setattr(L, 'execute_write', lambda sql, params=None: store['writes'].append(params))
    L._LIVE_CACHE.clear()
    return store


def snap(method, created, n=60):
    return [{'player_id': i, 'predicted_points': 5.0 + i / 10, 'chance_of_playing': None,
             'prediction_method': method, 'created_at': created} for i in range(1, n)]


def test_final_gameweeks_excludes_gw1_and_unchecked():
    assert L.final_gameweeks(BOOT) == [2, 3, 4, 5, 6, 7, 8]


def test_live_on_time_preferred(db):
    on_time = (DL[8] - timedelta(hours=2)).replace(tzinfo=None)
    db['snap'][8] = snap('ppg_x_fdr', on_time) + snap('ppg_x_fdr_reconstructed', on_time)
    xp, chance, rebuilt = L.load_xp('2026-27', 8, DL[8])
    assert not rebuilt and xp[1] == pytest.approx(5.1)


def test_late_live_snapshot_falls_back_to_reconstructed(db):
    late = (DL[2] + timedelta(hours=1)).replace(tzinfo=None)
    rows = snap('ppg_x_fdr', late)
    rows += [dict(r, prediction_method='ppg_x_fdr_reconstructed', predicted_points=1.0)
             for r in snap('ppg_x_fdr_reconstructed', late)]
    db['snap'][2] = rows
    xp, _, rebuilt = L.load_xp('2026-27', 2, DL[2])
    assert rebuilt and xp[1] == 1.0


def test_no_predictions_returns_none(db):
    assert L.load_xp('2026-27', 5, DL[5]) is None


def _all_snaps(db):
    for g in range(2, 9):
        db['snap'][g] = snap('ppg_x_fdr' if g == 8 else 'ppg_x_fdr_reconstructed',
                             (DL[g] - timedelta(hours=1)).replace(tzinfo=None))


def test_full_season_graded_and_cached_with_team_name_only(db):
    _all_snaps(db)
    cards = L.get_season_cards(123, '2026-27', BOOT, FakeClient())
    assert sorted(cards) == [2, 3, 4, 5, 6, 7, 8]
    assert cards[8]['status'] == 'graded' and not cards[8]['reconstructed']
    assert cards[3]['reconstructed']
    assert cards[3]['result']['transfers'][0]['element_out'] == 50
    assert len(db['writes']) == 7
    blob = repr(cards) + repr(db['writes'])
    assert 'Real' not in blob and 'Name' not in blob
    assert cards[2]['team_name'] == 'Lucky FC'


def test_cached_gameweeks_make_no_fpl_calls(db):
    _all_snaps(db)
    db['cache'] = {g: {'gameweek': g, 'status': 'graded'} for g in range(2, 9)}
    client = FakeClient()
    cards = L.get_season_cards(123, '2026-27', BOOT, client)
    assert client.calls == [] and len(cards) == 7 and db['writes'] == []


def test_fpl_failure_writes_nothing(db):
    _all_snaps(db)
    with pytest.raises(L.FPLUnavailable):
        L.get_season_cards(123, '2026-27', BOOT, FakeClient(fail_picks_gw=6))
    assert db['writes'] == []


def test_gameweeks_before_started_event_are_not_played(db):
    _all_snaps(db)
    client = FakeClient(started=5)
    cards = L.get_season_cards(123, '2026-27', BOOT, client)
    assert [cards[g]['status'] for g in (2, 3, 4)] == ['not_played'] * 3
    assert not any(c in client.calls for c in ('picks2', 'picks3', 'picks4'))
    assert cards[5]['status'] == 'graded'


def test_no_predictions_is_not_cached(db):
    _all_snaps(db)
    del db['snap'][4]
    cards = L.get_season_cards(123, '2026-27', BOOT, FakeClient())
    assert cards[4]['status'] == 'no_predictions'
    assert len(db['writes']) == 6


def test_unknown_team(db, monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(client, 'get_team_info', lambda team_id: None)
    with pytest.raises(L.TeamNotFound):
        L.get_season_cards(999999999, '2026-27', BOOT, client)
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_report_card_loader.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'services.report_card_loader'`

- [ ] **Step 3: Implement**

```python
# services/report_card_loader.py
"""
Decision report card: data loading and caching (spec §4).

Fetches public FPL data for any Team ID, picks the frozen xP source per
gameweek (live pre-deadline snapshot, else the labelled GW2-7 rebuild), grades
with services.report_card, and caches final gameweeks in report_cards.
Never stores the manager's real name: only the team name leaves get_team_info.
"""
import json
import logging
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from services.db import execute, execute_write
from services.report_card import GRADING_VERSION, grade_gameweek, grade_letters

logger = logging.getLogger(__name__)

LIVE, REBUILT = 'ppg_x_fdr', 'ppg_x_fdr_reconstructed'

# event/{gw}/live for final GWs never changes; share it across lookups.
_LIVE_CACHE: Dict[Tuple[str, int], dict] = {}


class ReportCardError(Exception):
    pass


class TeamNotFound(ReportCardError):
    pass


class FPLUnavailable(ReportCardError):
    pass


def _parse_deadline(s: str) -> datetime:
    return datetime.strptime(s, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)


def final_gameweeks(bootstrap: dict) -> List[int]:
    return sorted(e['id'] for e in bootstrap.get('events', [])
                  if e.get('finished') and e.get('data_checked') and e['id'] >= 2)


def deadlines(bootstrap: dict) -> Dict[int, datetime]:
    return {e['id']: _parse_deadline(e['deadline_time'])
            for e in bootstrap.get('events', []) if e.get('deadline_time')}


def load_xp(season: str, gw: int, deadline: datetime):
    """(xp, chance, reconstructed) for a GW, or None if no usable predictions.
    Live rows count only if captured before the deadline."""
    rows = execute(
        "SELECT player_id, predicted_points, chance_of_playing, prediction_method, created_at "
        "FROM prediction_snapshots "
        "WHERE season = %s AND gameweek = %s AND prediction_method IN (%s, %s)",
        (season, gw, LIVE, REBUILT),
    )
    by_method: Dict[str, list] = {}
    for r in rows:
        by_method.setdefault(r['prediction_method'], []).append(r)

    live = by_method.get(LIVE, [])
    if live:
        first = min(r['created_at'] for r in live).replace(tzinfo=timezone.utc)
        if first < deadline:
            return _maps(live) + (False,)
    if by_method.get(REBUILT):
        return _maps(by_method[REBUILT]) + (True,)
    return None


def _maps(rows):
    xp = {r['player_id']: float(r['predicted_points']) for r in rows}
    chance = {r['player_id']: r['chance_of_playing'] for r in rows
              if r['chance_of_playing'] is not None}
    return xp, chance


def cached_cards(team_id: int, season: str) -> Dict[int, dict]:
    rows = execute(
        "SELECT gameweek, payload FROM report_cards "
        "WHERE season = %s AND team_id = %s AND grading_version = %s",
        (season, team_id, GRADING_VERSION),
    )
    return {r['gameweek']: r['payload'] for r in rows}


def _live(client, season: str, gw: int) -> dict:
    key = (season, gw)
    if key not in _LIVE_CACHE:
        live = client.get_gw_live(gw)
        if not live:
            raise FPLUnavailable(f'event/{gw}/live')
        _LIVE_CACHE[key] = live
    return _LIVE_CACHE[key]


def _grade_one(client, season, gw, deadline, team_name, picks_data, transfers, names):
    base = {'gameweek': gw, 'team_name': team_name, 'reconstructed': False,
            'result': None, 'letters': None, 'names': {}}
    preds = load_xp(season, gw, deadline)
    if preds is None:
        return dict(base, status='no_predictions')
    xp, chance, rebuilt = preds
    live = _live(client, season, gw)
    gw_transfers = [{'element_in': t['element_in'], 'element_out': t['element_out']}
                    for t in transfers if t.get('event') == gw]
    result = grade_gameweek(
        picks=picks_data['picks'], transfers=gw_transfers,
        chip=picks_data.get('active_chip'),
        hit_cost=(picks_data.get('entry_history') or {}).get('event_transfers_cost', 0),
        xp=xp, chance=chance,
        actual={k: v.get('total_points', 0) for k, v in live.items()},
        minutes={k: v.get('minutes', 0) for k, v in live.items()},
    )
    involved = {p['element'] for p in picks_data['picks']}
    involved |= {e for t in gw_transfers for e in (t['element_in'], t['element_out'])}
    return dict(base, status='graded', reconstructed=rebuilt, result=result,
                letters=grade_letters(result),
                names={str(e): names.get(e, str(e)) for e in involved})


def get_season_cards(team_id: int, season: str, bootstrap: dict, client) -> Dict[int, dict]:
    """Every final GW's payload for a team. Cached GWs cost no FPL calls; new
    ones are written only once all of them computed without an FPL error."""
    finals = final_gameweeks(bootstrap)
    cards = {g: p for g, p in cached_cards(team_id, season).items() if g in finals}
    missing = [g for g in finals if g not in cards]
    if not missing:
        return cards

    entry = client.get_team_info(team_id)
    if not entry:
        raise TeamNotFound(team_id)
    team_name = str(entry.get('name') or f'Team {team_id}')
    started = int(entry.get('started_event') or 1)

    names = {e['id']: e.get('web_name', str(e['id'])) for e in bootstrap.get('elements', [])}
    dls = deadlines(bootstrap)
    transfers = None
    fresh: Dict[int, dict] = {}
    for gw in missing:
        if gw < started:
            fresh[gw] = {'gameweek': gw, 'team_name': team_name, 'status': 'not_played',
                         'reconstructed': False, 'result': None, 'letters': None, 'names': {}}
            continue
        picks_data = client.get_team_picks(team_id, gw)
        if not picks_data or 'picks' not in picks_data:
            raise FPLUnavailable(f'picks gw{gw}')
        if transfers is None:
            transfers = client.get_team_transfers(team_id)
            if transfers is None:
                raise FPLUnavailable('transfers')
        fresh[gw] = _grade_one(client, season, gw, dls[gw], team_name,
                               picks_data, transfers, names)

    for gw, payload in fresh.items():
        if payload['status'] == 'no_predictions':
            continue
        execute_write(
            "INSERT INTO report_cards "
            "(season, team_id, gameweek, grading_version, team_name, payload, reconstructed) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (season, team_id, gameweek, grading_version) DO UPDATE SET "
            "team_name = EXCLUDED.team_name, payload = EXCLUDED.payload, "
            "reconstructed = EXCLUDED.reconstructed, computed_at = NOW()",
            (season, team_id, gw, GRADING_VERSION, team_name,
             json.dumps(payload), payload['reconstructed']),
        )
    cards.update(fresh)
    return cards
```

`FPLAPIClient._make_request` returns `None` for both a 404 and a network error. The loader therefore treats a missing *entry* as `TeamNotFound` (the route has already fetched bootstrap successfully, so FPL is reachable), and missing *picks* for a GW on or after `started_event` as `FPLUnavailable`.

- [ ] **Step 4: Run to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_report_card_loader.py tests/test_prediction_method_scoping.py tests/test_season_scoping.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add services/report_card_loader.py tests/test_report_card_loader.py
git commit -m "Add report card loader with final-GW cache"
```

---

### Task 5: Rebuild GW2–7 predictions behind a GW8 gate

**Files:**
- Create: `scripts/reconstruct_predictions.py`
- Test: `tests/test_reconstruct_predictions.py`

**Interfaces:**
- Consumes: `snapshot_xp`, `FDR_DEFAULTS`, `PRICE_TIER_DEFAULTS`, `_fdr_bracket`, `_price_tier`, `POSITIONS_MAP` from `services.prediction_feedback`; `FPLAPIClient.get_bootstrap_static()`, `.get_fixtures()`, `.get_player_summary(id)`.
- Produces (pure, tested):
  - `form_as_of(history: list[dict], deadline: datetime) -> float`
  - `gw_inputs(history: list[dict], gw: int, fixtures_by_id: dict) -> tuple[float, list[int]] | None` → `(price, fdrs)`
  - `rebuild_gw(histories: dict[int, list], elements: dict[int, dict], gw: int, deadline: datetime, fixtures_by_id: dict, fdr_mult, price_mult) -> dict[int, float]`
  - `infer_multipliers(live_rows: list[dict]) -> tuple[callable, callable]`
  - `compare(rebuilt: dict[int, float], live: dict[int, float]) -> dict` → `{'r', 'mad', 'top20_overlap', 'n', 'passed'}`
  - CLI: `python scripts/reconstruct_predictions.py --season 2026-27 --validate-gw 8 --gws 2-7 [--write]`

Form rule: mean `total_points` over the player's history rows whose `kickoff_time` is in `[deadline − 30 days, deadline)`, rounded to 1 dp; no rows → 0. (FPL's form is points per match over the last 30 days; the gate checks this rule against the live snapshot's `form_value` too.)

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_reconstruct_predictions.py
from datetime import datetime, timedelta, timezone

import pytest

from scripts import reconstruct_predictions as R

DL = datetime(2026, 9, 12, 10, 0, tzinfo=timezone.utc)
FIX = {101: {'team_h': 1, 'team_a': 2, 'team_h_difficulty': 2, 'team_a_difficulty': 4},
       102: {'team_h': 3, 'team_a': 1, 'team_h_difficulty': 3, 'team_a_difficulty': 5}}


def row(days_before, pts, rnd=3, fixture=101, home=True, value=75):
    ko = (DL - timedelta(days=days_before)).strftime('%Y-%m-%dT%H:%M:%SZ')
    return {'round': rnd, 'kickoff_time': ko, 'total_points': pts, 'fixture': fixture,
            'was_home': home, 'value': value}


def test_form_uses_30_day_window_before_deadline():
    hist = [row(40, 20, rnd=1), row(20, 6, rnd=2), row(6, 3, rnd=3), row(-2, 15, rnd=4)]
    assert R.form_as_of(hist, DL) == 4.5


def test_form_zero_without_matches():
    assert R.form_as_of([], DL) == 0.0


def test_gw_inputs_take_club_from_history_not_bootstrap():
    # away at fixture 102 -> player's club is team_a (1), difficulty team_a_difficulty
    price, fdrs = R.gw_inputs([row(-1, 0, rnd=4, fixture=102, home=False, value=81)], 4, FIX)
    assert price == 8.1 and fdrs == [5]


def test_gw_inputs_double_and_blank():
    hist = [row(-1, 0, rnd=4, fixture=101), row(-3, 0, rnd=4, fixture=102, home=False)]
    assert R.gw_inputs(hist, 4, FIX)[1] == [2, 5]
    assert R.gw_inputs(hist, 5, FIX) is None


def test_infer_multipliers_from_live_rows():
    live = [
        {'form_value': 5.0, 'price': 7.0, 'next_fixture_fdr': 2, 'fdr_multiplier': 1.2,
         'predicted_points': 6.0, 'is_dgw': False},
        {'form_value': 4.0, 'price': 12.0, 'next_fixture_fdr': 4, 'fdr_multiplier': 0.8,
         'predicted_points': 2.88, 'is_dgw': False},
    ]
    fdr, price = R.infer_multipliers(live)
    assert fdr(1) == 1.2 and fdr(5) == 0.8 and fdr(3) == 1.0      # medium -> default
    assert price(7.0) == pytest.approx(1.0) and price(12.0) == pytest.approx(0.9)


def test_compare_gate():
    live = {i: float(i) for i in range(1, 41)}
    assert R.compare(dict(live), live)['passed']
    off = {i: v + (3 if i % 2 else -3) for i, v in live.items()}
    res = R.compare(off, live)
    assert not res['passed'] and res['mad'] == pytest.approx(3.0)
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_reconstruct_predictions.py -q`
Expected: FAIL with `ImportError` / `ModuleNotFoundError`

- [ ] **Step 3: Implement**

```python
#!/usr/bin/env python3
"""
Rebuild pre-deadline predictions for GWs that were never captured live (spec §5).

Validates first: rebuilds a GW that *was* captured live (default GW8) using
the multipliers inferred from those live rows, and compares. Only if the gate
passes (r >= 0.98, mean abs diff <= 0.15, top-20 overlap >= 18) does --write
store GW2-7 as prediction_method = 'ppg_x_fdr_reconstructed'. Those rows feed
the report card only, never the public Track Record.

    python scripts/reconstruct_predictions.py --season 2026-27 --validate-gw 8 --gws 2-7
    python scripts/reconstruct_predictions.py --season 2026-27 --validate-gw 8 --gws 2-7 --write
"""
import argparse
import os
import statistics
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.prediction_feedback import (FDR_DEFAULTS, POSITIONS_MAP,  # noqa: E402
                                          PRICE_TIER_DEFAULTS, _fdr_bracket,
                                          _price_tier, snapshot_xp)

METHOD = 'ppg_x_fdr_reconstructed'
GATE = {'r': 0.98, 'mad': 0.15, 'top20': 18}


def _ko(s):
    return datetime.strptime(s, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)


def form_as_of(history, deadline):
    start = deadline - timedelta(days=30)
    pts = [h['total_points'] for h in history
           if h.get('kickoff_time') and start <= _ko(h['kickoff_time']) < deadline]
    return round(sum(pts) / len(pts), 1) if pts else 0.0


def gw_inputs(history, gw, fixtures_by_id):
    rows = [h for h in history if h.get('round') == gw]
    if not rows:
        return None
    fdrs = []
    for h in rows:
        f = fixtures_by_id.get(h['fixture'])
        if f:
            fdrs.append(f['team_h_difficulty'] if h['was_home'] else f['team_a_difficulty'])
    return (rows[0]['value'] / 10.0, fdrs) if fdrs else None


def rebuild_gw(histories, elements, gw, deadline, fixtures_by_id, fdr_mult, price_mult):
    out = {}
    for pid, hist in histories.items():
        inputs = gw_inputs(hist, gw, fixtures_by_id)
        if not inputs:
            continue
        price, fdrs = inputs
        xp = snapshot_xp(form_as_of(hist, deadline), price, fdrs, fdr_mult, price_mult)
        if xp is not None:
            out[pid] = round(xp, 2)
    return out


def infer_multipliers(live_rows):
    """Recover the multipliers a live snapshot used: FDR from the stored
    fdr_multiplier, price tier from predicted / (form x fdr) on single-fixture
    rows. Brackets/tiers with no rows fall back to the defaults."""
    fdr_by, tier_by = {}, {}
    for r in live_rows:
        fdr_by.setdefault(_fdr_bracket(int(r['next_fixture_fdr'])), []).append(float(r['fdr_multiplier']))
        if not r['is_dgw'] and float(r['form_value']) > 0:
            tier_by.setdefault(_price_tier(float(r['price'])), []).append(
                float(r['predicted_points']) / (float(r['form_value']) * float(r['fdr_multiplier'])))
    fdr = {b: statistics.median(v) for b, v in fdr_by.items()}
    tier = {t: statistics.median(v) for t, v in tier_by.items()}
    return (lambda f: fdr.get(_fdr_bracket(f), FDR_DEFAULTS[_fdr_bracket(f)]['default']),
            lambda p: tier.get(_price_tier(p), PRICE_TIER_DEFAULTS[_price_tier(p)]['default']))


def compare(rebuilt, live):
    common = sorted(set(rebuilt) & set(live))
    a, b = [rebuilt[i] for i in common], [live[i] for i in common]
    r = statistics.correlation(a, b) if len(common) > 2 else 0.0
    mad = statistics.fmean(abs(x - y) for x, y in zip(a, b)) if common else float('inf')
    top = lambda d: set(sorted(d, key=d.get, reverse=True)[:20])
    overlap = len(top(rebuilt) & top(live))
    return {'r': r, 'mad': mad, 'top20_overlap': overlap, 'n': len(common),
            'only_live': len(set(live) - set(rebuilt)), 'only_rebuilt': len(set(rebuilt) - set(live)),
            'passed': r >= GATE['r'] and mad <= GATE['mad'] and overlap >= GATE['top20']}


def _gws(spec):
    lo, _, hi = spec.partition('-')
    return list(range(int(lo), int(hi or lo) + 1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--season', required=True)
    ap.add_argument('--validate-gw', type=int, default=8)
    ap.add_argument('--gws', default='2-7')
    ap.add_argument('--write', action='store_true')
    args = ap.parse_args()

    from dotenv import load_dotenv
    load_dotenv()
    import psycopg2.extras
    from scripts.fpl_api_client import FPLAPIClient
    from services.db import execute, get_pool

    client = FPLAPIClient()
    boot = client.get_bootstrap_static()
    fixtures_by_id = {f['id']: f for f in client.get_fixtures() or []}
    dls = {e['id']: _ko(e['deadline_time']) for e in boot['events']}
    elements = {e['id']: e for e in boot['elements']}

    print(f'Fetching {len(elements)} player histories (one-time, ~0.5s each)...')
    histories = {}
    for i, pid in enumerate(elements, 1):
        summary = client.get_player_summary(pid)
        if summary is None:
            sys.exit(f'element-summary/{pid} failed; aborting with nothing written')
        histories[pid] = summary.get('history', [])
        if i % 100 == 0:
            print(f'  {i}/{len(elements)}')

    live_rows = execute(
        "SELECT player_id, predicted_points, form_value, price, next_fixture_fdr, "
        "fdr_multiplier, is_dgw FROM prediction_snapshots "
        "WHERE season = %s AND gameweek = %s AND prediction_method = 'ppg_x_fdr'",
        (args.season, args.validate_gw))
    if not live_rows:
        sys.exit(f'No live snapshot for GW{args.validate_gw}; cannot validate')
    fdr_m, price_m = infer_multipliers(live_rows)
    rebuilt = rebuild_gw(histories, elements, args.validate_gw, dls[args.validate_gw],
                         fixtures_by_id, fdr_m, price_m)
    res = compare(rebuilt, {r['player_id']: float(r['predicted_points']) for r in live_rows})
    print(f"GW{args.validate_gw} gate: r={res['r']:.4f} mad={res['mad']:.3f} "
          f"top20={res['top20_overlap']} n={res['n']} only_live={res['only_live']} "
          f"only_rebuilt={res['only_rebuilt']} -> {'PASS' if res['passed'] else 'FAIL'}")
    if not res['passed']:
        sys.exit('Gate failed: nothing written. Fallback: launch the report card from GW8.')

    # GW2-7 used the multipliers in force then. Unless the season had
    # recalibrated rows before GW8 (checked in Step 6), that is the defaults.
    default_fdr = lambda f: FDR_DEFAULTS[_fdr_bracket(f)]['default']
    default_price = lambda p: PRICE_TIER_DEFAULTS[_price_tier(p)]['default']
    out = []
    for gw in _gws(args.gws):
        n_fix = sum(1 for f in fixtures_by_id.values() if f.get('event') == gw)
        preds = rebuild_gw(histories, elements, gw, dls[gw], fixtures_by_id,
                           default_fdr, default_price)
        print(f'GW{gw}: {len(preds)} players, {n_fix} fixtures currently in this GW')
        for pid, xp in preds.items():
            e = elements[pid]
            price, fdrs = gw_inputs(histories[pid], gw, fixtures_by_id)
            out.append((args.season, gw, pid, e.get('web_name', ''),
                        POSITIONS_MAP.get(e.get('element_type'), '???'), xp,
                        form_as_of(histories[pid], dls[gw]), price, fdrs[0],
                        default_fdr(fdrs[0]), len(fdrs) > 1, METHOD, None))

    if not args.write:
        print(f'Dry run: {len(out)} rows would be written. Re-run with --write.')
        return
    pool = get_pool()
    conn = pool.getconn()
    try:
        with conn.cursor() as cur:
            psycopg2.extras.execute_values(cur, """
                INSERT INTO prediction_snapshots
                  (season, gameweek, player_id, player_name, position, predicted_points,
                   form_value, price, next_fixture_fdr, fdr_multiplier, is_dgw,
                   prediction_method, chance_of_playing)
                VALUES %s
                ON CONFLICT (season, gameweek, player_id, prediction_method) DO UPDATE SET
                  predicted_points = EXCLUDED.predicted_points, form_value = EXCLUDED.form_value,
                  price = EXCLUDED.price, next_fixture_fdr = EXCLUDED.next_fixture_fdr,
                  fdr_multiplier = EXCLUDED.fdr_multiplier, is_dgw = EXCLUDED.is_dgw,
                  created_at = NOW()
            """, out)
        conn.commit()
        print(f'Wrote {len(out)} reconstructed rows.')
    finally:
        pool.putconn(conn)


if __name__ == '__main__':
    main()
```

Reconstructed rows get `created_at = NOW()`, which is after the GW deadline. That is fine: the loader only applies the before-deadline test to *live* rows.

- [ ] **Step 4: Run to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_reconstruct_predictions.py -q`
Expected: PASS (6 tests). `statistics.correlation` needs Python ≥ 3.10; the venv is 3.12.

- [ ] **Step 5: Commit**

```bash
git add scripts/reconstruct_predictions.py tests/test_reconstruct_predictions.py
git commit -m "Add GW2-7 prediction rebuild with GW8 validation gate"
```

- [ ] **Step 6: Check which multipliers GW2–7 used** (read-only, prod DB)

Run:
```bash
.venv/bin/python -c "
from dotenv import load_dotenv; load_dotenv()
from services.db import execute
for t in ('fdr_multipliers', 'price_tier_multipliers'):
    print(t, execute(f\"SELECT * FROM {t} WHERE season = '2026-27'\"))
"
```
Expected: no rows, or rows whose update timestamp is after the GW8 deadline → defaults are correct for GW2–7. If rows were updated before GW7's deadline, stop and report to the user before writing: the defaults would then be wrong for the later rebuilt weeks.

- [ ] **Step 7: Dry run the gate** (read-only on DB; ~6 minutes of FPL calls)

Run: `.venv/bin/python scripts/reconstruct_predictions.py --season 2026-27 --validate-gw 8 --gws 2-7`
Expected: a `GW8 gate:` line. If `FAIL`, stop and report the numbers to the user (accepted fallback: launch from GW8). If `PASS`, report the numbers and the per-GW counts, then ask before Step 8.

- [ ] **Step 8: Write the rows** (prod DB write; user's go-ahead from Step 7)

Run: `.venv/bin/python scripts/reconstruct_predictions.py --season 2026-27 --validate-gw 8 --gws 2-7 --write`
Expected: `Wrote N reconstructed rows.` with N roughly 6 × the per-GW counts.

---

### Task 6: Share card builder

**Files:**
- Modify: `services/share_cards.py` (add builder before `CARD_BUILDERS`, register it)
- Modify: `tests/test_share_cards.py`

**Interfaces:**
- Consumes: payload from Task 4 (`status == 'graded'`).
- Produces: `report_card_card(p: dict) -> str`, registered as `CARD_BUILDERS['report-card']`, so `build_svg('report-card', payload)` works.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_share_cards.py`)

```python
REPORT = {
    'gameweek': 9, 'team_name': 'Lucky FC', 'status': 'graded', 'reconstructed': False,
    'result': {'decisions_xp': 1.84, 'luck_pts': -6.5, 'hit_cost': 0, 'chip': None,
               'not_graded': 0,
               'captain': {'element': 1, 'benchmark_xp': 7.2, 'best_element': 2,
                           'best_xp': 8.1, 'gap': -0.9, 'armband_element': 1,
                           'armband_actual': 2, 'luck': -5.2, 'extra': 1},
               'transfers': [{'element_in': 3, 'element_out': 4, 'graded': True,
                              'process': 0.6, 'luck': -2.0, 'actual_diff': -1}]},
    'letters': {'decisions': 'A', 'luck': 'D', 'verdict': 'Good calls, bad luck'},
    'names': {'1': 'Haaland', '2': 'Salah', '3': 'Saka', '4': 'Mbeumo'},
}


def test_report_card_builder():
    svg = share_cards.build_svg('report-card', REPORT)
    for text in ('GW9 REPORT CARD', 'Good calls, bad luck', '+1.8 xP', '−6.5 pts',
                 'Haaland', 'Salah', 'Lucky FC', 'fanap.sbs/report-card'):
        assert text in svg


def test_report_card_marks_reconstructed():
    assert 'rebuilt' in share_cards.build_svg('report-card', dict(REPORT, reconstructed=True))


def test_team_name_escaped_and_truncated():
    p = dict(REPORT, team_name='<script>' + 'x' * 60 + ' 🦊')
    svg = share_cards.build_svg('report-card', p)
    assert '<script>' not in svg and '&lt;script&gt;' in svg
    assert 'x' * 40 not in svg
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_share_cards.py -q -k report`
Expected: FAIL with `ValueError: unknown card type: report-card`

- [ ] **Step 3: Implement**

```python
def _letter_color(letter: str) -> str:
    return {'A+': GREEN, 'A': GREEN, 'B': TEAL2, 'C': YEL}.get(letter, RED)


def _signed(v: float, unit: str) -> str:
    return f'{"+" if v >= 0 else "−"}{abs(v):.1f} {unit}'


def report_card_card(p: Dict) -> str:
    """Decision report card — decisions vs luck for one manager's gameweek."""
    gw = p.get("gameweek", "")
    res, let = p.get("result") or {}, p.get("letters") or {}
    names = p.get("names") or {}
    team = str(p.get("team_name", ""))
    team = team if len(team) <= 28 else team[:27] + "…"
    b = _tag(f"GW{gw} REPORT CARD")
    for i, (label, letter, value) in enumerate((
            ("Decisions", let.get("decisions", "—"), _signed(float(res.get("decisions_xp") or 0), "xP")),
            ("Luck", let.get("luck", "—"), _signed(float(res.get("luck_pts") or 0), "pts")))):
        x = 64 + i * 400
        b += (f'<text x="{x}" y="200" font-family="{FM}" font-size="28" fill="{MUTE}">'
              f'{label}</text>')
        b += (f'<text x="{x}" y="330" font-family="{FH}" font-weight="bold" font-size="140" '
              f'fill="{_letter_color(letter)}">{_esc(letter)}</text>')
        b += (f'<text x="{x + 190}" y="320" font-family="{FH}" font-size="40" '
              f'fill="{TEXT}">{_esc(value)}</text>')
    b += (f'<text x="64" y="420" font-family="{FH}" font-weight="bold" font-size="52" '
          f'fill="{TEXT}">{_esc(let.get("verdict", ""))}</text>')
    cap = res.get("captain")
    if cap:
        mine = names.get(str(cap["element"]), "—")
        ours = names.get(str(cap["best_element"]), "—")
        line = f"Captain: {mine}" + ("  ·  fanap agreed" if mine == ours else f"  ·  fanap: {ours}")
        b += (f'<text x="64" y="490" font-family="{FH}" font-size="34" '
              f'fill="{MUTE}">{_esc(line)}</text>')
    if p.get("reconstructed"):
        b += (f'<text x="{W-64}" y="490" text-anchor="end" font-family="{FM}" font-size="24" '
              f'fill="{MUTE}">xP rebuilt after the fact</text>')
    b += (f'<text x="{W-64}" y="{H-44}" text-anchor="end" font-family="{FM}" '
          f'font-size="30" fill="{MUTE}">{URL}/report-card</text>')
    b += (f'<text x="64" y="{H-44}" font-family="{FH}" font-size="28" '
          f'fill="{MUTE}">{_esc(team)}</text>')
    return _wrap(b)
```

Add `"report-card": report_card_card,` to `CARD_BUILDERS`. The footer is written inline rather than via `_footer` because the URL carries a path.

- [ ] **Step 4: Run to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_share_cards.py -q`
Expected: PASS (the PNG test is skipped if Cairo is missing)

- [ ] **Step 5: Render once and look at it** (macOS: register fonts as in the PR #79 session, `scratchpad/render_with_fonts.py`, or accept the Helvetica fallback for a layout check)

Run: `.venv/bin/python -c "from tests.test_share_cards import REPORT; from services.share_cards import build_svg, render_png; open('/private/tmp/claude-501/-Users-gg-projects-fanap/7e382102-f334-43e0-8966-561654174988/scratchpad/report_card.png','wb').write(render_png(build_svg('report-card', REPORT)))"`
Then Read the PNG. Expected: nothing overlaps; letters, verdict, captain line, team name and URL all visible.

- [ ] **Step 6: Commit**

```bash
git add services/share_cards.py tests/test_share_cards.py
git commit -m "Add report card share image"
```

---

### Task 7: Routes, templates, flag, rate limit, OG tags

**Files:**
- Create: `routes/report_card.py`, `templates/report_card.html`, `templates/report_card_lookup.html`
- Modify: `flask_app.py:90-130` (import + register `report_card_bp`)
- Test: `tests/test_report_card_routes.py`

**Interfaces:**
- Consumes: `get_season_cards`, `cached_cards`, `final_gameweeks`, `TeamNotFound`, `FPLUnavailable` (Task 4); `build_svg`, `render_png` (Task 6); `services.rate_limit.enforce`; `services.season.get_current_season`.
- Produces: endpoints `report_card.lookup` (`/report-card`), `report_card.card` (`/report-card/<int:team_id>`), `report_card.card_png` (`/share/report-card/<int:team_id>/<int:gw>.png`); helper `report_card_enabled() -> bool` (Task 9 uses it in templates via a context processor).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_report_card_routes.py
import pytest

import routes.report_card as rc
from flask_app import app
from tests.test_share_cards import REPORT

BOOT = {'events': [{'id': g, 'finished': True, 'data_checked': True,
                    'deadline_time': '2026-09-01T10:00:00Z'} for g in range(1, 10)],
        'elements': []}
CARDS = {g: dict(REPORT, gameweek=g) for g in range(2, 10)}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv('REPORT_CARD_ENABLED', '1')
    monkeypatch.setattr(rc, '_bootstrap', lambda: BOOT)
    monkeypatch.setattr(rc, 'cached_cards', lambda team_id, season: {})
    monkeypatch.setattr(rc, 'get_season_cards', lambda *a, **k: CARDS)
    monkeypatch.setattr('services.rate_limit.enforce', lambda *a, **k: (True, 0))
    app.config['TESTING'] = True
    with app.test_client() as c:
        yield c


def test_flag_off_404(client, monkeypatch):
    monkeypatch.delenv('REPORT_CARD_ENABLED')
    assert client.get('/report-card').status_code == 404
    assert client.get('/report-card/123').status_code == 404
    assert client.get('/share/report-card/123/9.png').status_code == 404


def test_lookup_form_and_redirect(client):
    assert b'Team ID' in client.get('/report-card').data
    resp = client.get('/report-card?team_id=123')
    assert resp.status_code == 302 and resp.headers['Location'].endswith('/report-card/123')


def test_page_defaults_to_latest_gw_with_og_tags(client):
    html = client.get('/report-card/123').get_data(as_text=True)
    assert 'GW9' in html and 'Good calls, bad luck' in html and 'Lucky FC' in html
    assert '/share/report-card/123/9.png' in html and 'og:image' in html


@pytest.mark.parametrize('gw', ['1', '40', 'abc'])
def test_out_of_range_gw_falls_back_to_latest(client, gw):
    assert 'GW9 report card' in client.get(f'/report-card/123?gw={gw}').get_data(as_text=True)


def test_unknown_team_404(client, monkeypatch):
    def boom(*a, **k):
        raise rc.TeamNotFound(1)
    monkeypatch.setattr(rc, 'get_season_cards', boom)
    resp = client.get('/report-card/999999999')
    assert resp.status_code == 404 and b"couldn't find" in resp.data.lower()


def test_non_numeric_team_id_404(client):
    assert client.get('/report-card/abc').status_code == 404


def test_fpl_down_503(client, monkeypatch):
    def boom(*a, **k):
        raise rc.FPLUnavailable('x')
    monkeypatch.setattr(rc, 'get_season_cards', boom)
    resp = client.get('/report-card/123')
    assert resp.status_code == 503 and b"Couldn't reach FPL" in resp.data


def test_uncached_lookup_rate_limited(client, monkeypatch):
    monkeypatch.setattr('services.rate_limit.enforce', lambda *a, **k: (False, 42))
    resp = client.get('/report-card/123')
    assert resp.status_code == 429 and resp.headers['Retry-After'] == '42'


def test_cached_lookup_not_rate_limited(client, monkeypatch):
    monkeypatch.setattr(rc, 'cached_cards', lambda team_id, season: CARDS)
    monkeypatch.setattr('services.rate_limit.enforce', lambda *a, **k: (False, 42))
    assert client.get('/report-card/123').status_code == 200


def test_png_from_cache_only(client, monkeypatch):
    monkeypatch.setattr(rc, 'render_png', lambda svg: b'PNG')
    assert client.get('/share/report-card/123/9.png').status_code == 404   # not cached
    monkeypatch.setattr(rc, 'cached_cards', lambda team_id, season: CARDS)
    resp = client.get('/share/report-card/123/9.png')
    assert resp.status_code == 200 and resp.mimetype == 'image/png'
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_report_card_routes.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'routes.report_card'`

- [ ] **Step 3: Implement the blueprint**

```python
# routes/report_card.py
"""
Decision report card: grade any FPL Team ID's captain and transfers in
expected points (decisions vs luck). Public, free, behind REPORT_CARD_ENABLED.
Spec: docs/superpowers/specs/2026-10-29-decision-report-card-design.md
"""
import logging
import os

from flask import (Blueprint, Response, abort, redirect, render_template,
                   request, url_for)

from services import rate_limit
from services.report_card_loader import (FPLUnavailable, TeamNotFound,
                                         cached_cards, final_gameweeks,
                                         get_season_cards)
from services.season import get_current_season
from services.share_cards import build_svg, render_png

logger = logging.getLogger(__name__)

report_card_bp = Blueprint('report_card', __name__)

LOOKUP_LIMITS = [(20, 3600)]


def report_card_enabled() -> bool:
    return os.getenv('REPORT_CARD_ENABLED', '').strip().lower() in ('1', 'true', 'yes')


@report_card_bp.before_request
def _gate():
    if not report_card_enabled():
        abort(404)


@report_card_bp.app_context_processor
def _inject_flag():
    return {'report_card_enabled': report_card_enabled()}


def _bootstrap():
    from scripts.fpl_api_client import FPLAPIClient
    return FPLAPIClient().get_bootstrap_static()


def _error(message: str, status: int, retry_after: int = 0):
    resp = render_template('report_card_lookup.html', error=message), status
    if retry_after:
        return (*resp, {'Retry-After': str(retry_after)})
    return resp


@report_card_bp.route('/report-card')
def lookup():
    team_id = request.args.get('team_id', '').strip()
    if team_id:
        if not team_id.isdigit():
            return _error('A Team ID is the number in your FPL points-page URL.', 400)
        return redirect(url_for('report_card.card', team_id=int(team_id)))
    return render_template('report_card_lookup.html', error=None)


@report_card_bp.route('/report-card/<int:team_id>')
def card(team_id):
    season = get_current_season()
    bootstrap = _bootstrap()
    if not bootstrap:
        return _error("Couldn't reach FPL. Try again shortly.", 503)
    finals = final_gameweeks(bootstrap)
    if not finals:
        return _error('No gameweeks to grade yet. Check back after GW2.', 404)

    if set(finals) - set(cached_cards(team_id, season)):
        allowed, retry = rate_limit.enforce('report_card_lookup', request.remote_addr or 'anon',
                                            LOOKUP_LIMITS)
        if not allowed:
            return _error('Too many new lookups from your network. Try again later.', 429, retry)

    from scripts.fpl_api_client import FPLAPIClient
    try:
        cards = get_season_cards(team_id, season, bootstrap, FPLAPIClient())
    except TeamNotFound:
        return _error(f"We couldn't find FPL team {team_id}. Check the Team ID.", 404)
    except FPLUnavailable:
        logger.warning('report card: FPL unavailable for team %s', team_id, exc_info=True)
        return _error("Couldn't reach FPL. Try again shortly.", 503)

    gw = request.args.get('gw', type=int)
    if gw not in cards:
        gw = max(cards)
    gws = sorted(cards)
    i = gws.index(gw)
    return render_template(
        'report_card.html', team_id=team_id, gw=gw, card=cards[gw],
        strip=[cards[g] for g in gws],
        prev_gw=gws[i - 1] if i > 0 else None,
        next_gw=gws[i + 1] if i + 1 < len(gws) else None,
        image_url=url_for('report_card.card_png', team_id=team_id, gw=gw, _external=True),
        page_url=url_for('report_card.card', team_id=team_id, gw=gw, _external=True),
    )


@report_card_bp.route('/share/report-card/<int:team_id>/<int:gw>.png')
def card_png(team_id, gw):
    payload = cached_cards(team_id, get_current_season()).get(gw)
    if not payload or payload.get('status') != 'graded':
        abort(404)
    try:
        png = render_png(build_svg('report-card', payload))
    except Exception:
        logger.error('report card PNG render failed', exc_info=True)
        abort(500)
    resp = Response(png, mimetype='image/png')
    resp.headers['Cache-Control'] = 'public, max-age=86400'
    return resp
```

`rate_limit.enforce` is called through the module (not imported by name) so the existing test pattern of patching `services.rate_limit.enforce` works.

- [ ] **Step 4: Register in `flask_app.py`**

After `from routes.squad_builder import squad_builder_bp` add `from routes.report_card import report_card_bp`, and after `app.register_blueprint(squad_builder_bp)` add `app.register_blueprint(report_card_bp)`.

- [ ] **Step 5: Create `templates/report_card_lookup.html`**

```html
{% extends "base.html" %}
{% block title %}Fanap: Decision Report Card{% endblock %}
{% block content %}
<div class="max-w-xl mx-auto py-10">
    <span class="text-primary text-xs font-bold uppercase tracking-widest">Decision Report Card</span>
    <h1 class="text-white text-3xl md:text-4xl font-condensed font-bold tracking-tight uppercase mt-1">
        Good manager, or just lucky?
    </h1>
    <p class="text-gray-400 mt-3">
        We grade every captain pick and transfer on what was knowable at the deadline,
        then show how much of your score was luck. Free, no account needed.
    </p>
    {% if error %}
    <div class="mt-6 p-4 rounded-lg border border-red-500/40 bg-red-500/10 text-red-300 text-sm">{{ error }}</div>
    {% endif %}
    <form method="get" action="{{ url_for('report_card.lookup') }}" class="mt-6 flex gap-2">
        <label for="team_id" class="sr-only">Team ID</label>
        <input id="team_id" name="team_id" inputmode="numeric" pattern="[0-9]*" required
               placeholder="Your FPL Team ID"
               class="flex-1 bg-card-dark border border-border-dark rounded-lg px-4 py-3 text-white focus:outline-none focus:border-primary">
        <button class="px-5 py-3 rounded-lg bg-primary text-white font-bold">Grade my team</button>
    </form>
    <p class="text-gray-500 text-xs mt-3">
        Team ID: the number in the address bar on your FPL Points page
        (fantasy.premierleague.com/entry/<strong>1234567</strong>/event/9).
    </p>
</div>
{% endblock %}
```

- [ ] **Step 6: Create `templates/report_card.html`**

```html
{% extends "base.html" %}
{% set res = card.result or {} %}
{% set let = card.letters or {} %}
{% block title %}Fanap: {{ card.team_name }} GW{{ gw }} Report Card{% endblock %}
{% block extra_head %}
<meta property="og:type" content="website"/>
<meta property="og:site_name" content="Fanap"/>
<meta property="og:title" content="{{ card.team_name }}: GW{{ gw }} report card"/>
<meta property="og:description" content="{{ let.verdict or 'Decisions vs luck, graded in expected points.' }}"/>
<meta property="og:url" content="{{ page_url }}"/>
{% if card.status == 'graded' %}
<meta property="og:image" content="{{ image_url }}"/>
<meta property="og:image:width" content="1200"/>
<meta property="og:image:height" content="630"/>
<meta name="twitter:image" content="{{ image_url }}"/>
{% endif %}
<meta name="twitter:card" content="summary_large_image"/>
<meta name="twitter:title" content="{{ card.team_name }}: GW{{ gw }} report card"/>
{% endblock %}
{% macro letter_class(l) -%}
{%- if l in ('A+', 'A') %}text-green-400{% elif l == 'B' %}text-primary{% elif l == 'C' %}text-yellow-400{% else %}text-red-400{% endif -%}
{%- endmacro %}
{% macro signed(v) -%}{{ '+' if v >= 0 else '−' }}{{ '%.1f'|format(v|abs) }}{%- endmacro %}
{% block content %}
<div class="flex flex-wrap justify-between items-end gap-4 border-b border-border-dark pb-6 mb-6">
    <div>
        <span class="text-primary text-xs font-bold uppercase tracking-widest">{{ card.team_name }}</span>
        <h1 class="text-white text-3xl md:text-4xl font-condensed font-bold tracking-tight uppercase mt-1">GW{{ gw }} report card</h1>
        {% if card.reconstructed %}
        <p class="text-gray-500 text-xs mt-1">This gameweek's expected points were rebuilt after the fact from public data (fanap started saving predictions live at GW8).</p>
        {% endif %}
    </div>
    <div class="flex items-center gap-2 text-sm">
        {% if prev_gw %}<a href="{{ url_for('report_card.card', team_id=team_id, gw=prev_gw) }}" class="px-3 py-2 bg-card-dark border border-border-dark rounded-lg text-gray-300 hover:text-white">‹ GW{{ prev_gw }}</a>{% endif %}
        {% if next_gw %}<a href="{{ url_for('report_card.card', team_id=team_id, gw=next_gw) }}" class="px-3 py-2 bg-card-dark border border-border-dark rounded-lg text-gray-300 hover:text-white">GW{{ next_gw }} ›</a>{% endif %}
    </div>
</div>

{% if card.status == 'not_played' %}
<p class="text-gray-400">This team hadn't started yet in GW{{ gw }}.</p>
{% elif card.status == 'no_predictions' %}
<p class="text-gray-400">We don't have deadline predictions for GW{{ gw }}, so it can't be graded.</p>
{% else %}
<!-- 1. Headline -->
<div class="grid grid-cols-2 gap-4">
    <div class="bg-card-dark border border-border-dark rounded-xl p-5">
        <div class="text-gray-400 text-xs uppercase tracking-widest">Decisions</div>
        <div class="text-6xl font-bold {{ letter_class(let.decisions) }}">{{ let.decisions }}</div>
        <div class="text-white">{{ signed(res.decisions_xp) }} xP vs the best options you had</div>
    </div>
    <div class="bg-card-dark border border-border-dark rounded-xl p-5">
        <div class="text-gray-400 text-xs uppercase tracking-widest">Luck</div>
        <div class="text-6xl font-bold {{ letter_class(let.luck) }}">{{ let.luck }}</div>
        <div class="text-white">{{ signed(res.luck_pts) }} pts vs expected</div>
    </div>
</div>
<p class="text-white text-xl font-bold mt-4">{{ let.verdict }}</p>

<!-- 2. Captain -->
<h2 class="text-white font-bold uppercase tracking-wide mt-8 mb-2">Captain</h2>
{% if res.captain %}
{% set c = res.captain %}
<div class="bg-card-dark border border-border-dark rounded-xl p-4 text-sm text-gray-300">
    You: <strong class="text-white">{{ card.names[c.element|string] }}</strong> ({{ c.benchmark_xp }} xP)
    · Fanap: <strong class="text-white">{{ card.names[c.best_element|string] }}</strong> ({{ c.best_xp }} xP)
    · Armband returned {{ c.armband_actual }} pts{% if c.extra == 2 %} (Triple Captain){% endif %}
    {% if c.armband_element and c.armband_element != c.element %}· vice took the armband{% endif %}
</div>
{% else %}
<p class="text-gray-500 text-sm">Not graded: we had no deadline prediction for your captain.</p>
{% endif %}

<!-- 3. Transfers -->
<h2 class="text-white font-bold uppercase tracking-wide mt-8 mb-2">Transfers</h2>
{% if res.transfers %}
<table class="w-full text-sm text-gray-300">
    <thead><tr class="text-gray-500 text-xs uppercase"><th class="text-left py-1">In → Out</th><th class="text-right">xP diff</th><th class="text-right">Actual diff</th></tr></thead>
    <tbody>
    {% for t in res.transfers %}
    <tr class="border-t border-border-dark">
        <td class="py-2">{{ card.names[t.element_in|string] }} → {{ card.names[t.element_out|string] }}</td>
        <td class="text-right">{% if t.graded %}{{ signed(t.process) }}{% else %}<span class="text-gray-500">not graded</span>{% endif %}</td>
        <td class="text-right">{{ '+' if t.actual_diff >= 0 }}{{ t.actual_diff }}</td>
    </tr>
    {% endfor %}
    </tbody>
</table>
{% if res.hit_cost %}<p class="text-gray-400 text-sm mt-2">Hits: −{{ res.hit_cost }} (counted against decisions)</p>{% endif %}
{% else %}
<p class="text-gray-500 text-sm">No transfers this gameweek{% if res.chip %} ({{ res.chip }}){% endif %}.</p>
{% endif %}
{% endif %}

<!-- 4. Season strip -->
<h2 class="text-white font-bold uppercase tracking-wide mt-8 mb-2">Season</h2>
<div class="flex gap-1 items-end h-24">
    {% for s in strip %}
    {% set d = (s.result.decisions_xp if s.result else 0) %}
    <a href="{{ url_for('report_card.card', team_id=team_id, gw=s.gameweek) }}"
       title="GW{{ s.gameweek }}{% if s.result %}: {{ signed(d) }} xP{% endif %}{% if s.reconstructed %} (rebuilt){% endif %}"
       class="flex-1 rounded-t {{ 'bg-green-500' if d >= 0 else 'bg-red-500' }} {{ 'opacity-50' if s.reconstructed }} {{ 'ring-2 ring-white' if s.gameweek == gw }}"
       style="height: {{ [8, (d|abs * 12)|int]|max if s.result else 4 }}px"></a>
    {% endfor %}
</div>
<p class="text-gray-500 text-xs mt-1">Decisions per gameweek. Faded bars use rebuilt predictions.</p>

<!-- 5. Calls to action -->
<div class="flex flex-wrap gap-3 mt-8">
    {% if card.status == 'graded' %}
    <a href="https://twitter.com/intent/tweet?text={{ ('My FPL GW' ~ gw ~ ' report card: ' ~ let.verdict)|urlencode }}&url={{ page_url|urlencode }}"
       target="_blank" rel="noopener" class="px-4 py-2 rounded-lg bg-primary text-white font-bold">Share card</a>
    <a href="{{ image_url }}" target="_blank" class="px-4 py-2 rounded-lg border border-border-dark text-gray-300">Download image</a>
    {% endif %}
    <a href="{{ url_for('report_card.lookup') }}" class="px-4 py-2 rounded-lg border border-border-dark text-gray-300">Grade a rival</a>
    <a href="/" class="px-4 py-2 rounded-lg border border-border-dark text-gray-300">Connect your team for the full breakdown</a>
</div>
{% endblock %}
```

- [ ] **Step 7: Run to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_report_card_routes.py tests/test_share_cards.py -q`
Expected: PASS. If the `/` "connect" link should point at a specific onboarding endpoint, use `url_for('onboarding.<endpoint>')` after checking `routes/onboarding.py`.

- [ ] **Step 8: Smoke-test locally against real FPL** (no DB writes: run with a local DB or skip the write by leaving `DATABASE_URL` pointing at prod only with the user's OK)

Run: `REPORT_CARD_ENABLED=1 .venv/bin/python flask_app.py` and open `/report-card/<a known Team ID>`. Check the page renders, prev/next work, and `/share/report-card/<id>/<gw>.png` returns the image.

- [ ] **Step 9: Commit**

```bash
git add routes/report_card.py templates/report_card.html templates/report_card_lookup.html flask_app.py tests/test_report_card_routes.py
git commit -m "Add report card page, share image route, flag and rate limit"
```

---

### Task 8: Calibrate cutoffs and run the skill check

**Files:**
- Create: `scripts/calibrate_report_card.py`
- Test: `tests/test_calibrate_report_card.py`
- Modify: `services/report_card.py` (`GRADING_VERSION = 1`, `CUTOFFS` from the run)
- Create: `docs/report_card_calibration.md` (from the run's output)

**Interfaces:**
- Consumes: `get_season_cards` (Task 4), `final_gameweeks`; `FPLAPIClient.get_bootstrap_static()`, `.get_league_standings(314, page)` (league 314 = Overall).
- Produces (pure, tested):
  - `cutoffs_from(values: list[float]) -> list[tuple[str, float]]` — quantile thresholds: A+ top 3%, A top 10%, B top 35%, C top 65%, D top 90%, F the rest
  - `skill_test(top: list[float], random: list[float]) -> dict` → `{'mean_top', 'mean_random', 'z', 'p', 'passed'}` (one-sided Welch z-test with the normal approximation, `p < 0.05`)

The calibration grades with `GRADING_VERSION = 0`, so its cache rows never mix with v1 cards.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_calibrate_report_card.py
import random

import pytest

from scripts import calibrate_report_card as C


def test_cutoffs_split_at_target_shares():
    values = list(range(1000))                       # 0..999
    cut = dict(C.cutoffs_from(values))
    assert [l for l, _ in C.cutoffs_from(values)] == ['A+', 'A', 'B', 'C', 'D']
    share = lambda t: sum(v >= t for v in values) / len(values)
    assert share(cut['A']) == pytest.approx(0.10, abs=0.01)
    assert 1 - share(cut['D']) == pytest.approx(0.10, abs=0.01)


def test_skill_test_detects_a_real_gap():
    rng = random.Random(1)
    top = [rng.gauss(2.0, 3) for _ in range(50)]
    rnd = [rng.gauss(0.0, 3) for _ in range(300)]
    res = C.skill_test(top, rnd)
    assert res['passed'] and res['p'] < 0.05


def test_skill_test_rejects_no_gap():
    rng = random.Random(2)
    res = C.skill_test([rng.gauss(-0.5, 3) for _ in range(50)],
                       [rng.gauss(0, 3) for _ in range(300)])
    assert not res['passed']
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_calibrate_report_card.py -q`
Expected: FAIL with `ImportError`

- [ ] **Step 3: Implement**

```python
#!/usr/bin/env python3
"""
Calibrate the report card (spec §7): grade ~300 random managers and ~50 from
the overall top 1k, set letter cutoffs so ~10% of gameweeks land at A or above
and ~10% at F, and check that top managers' decisions beat random ones'
(one-sided, p < 0.05). Prints a markdown summary for docs/report_card_calibration.md.

    python scripts/calibrate_report_card.py --season 2026-27 --random 300 --top 50
"""
import argparse
import math
import os
import random
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Share of gameweeks at or above each letter.
TARGETS = [('A+', 0.03), ('A', 0.10), ('B', 0.35), ('C', 0.65), ('D', 0.90)]


def cutoffs_from(values):
    s = sorted(values, reverse=True)
    return [(letter, round(s[min(len(s) - 1, int(share * len(s)))], 2))
            for letter, share in TARGETS]


def skill_test(top, rnd):
    mt, mr = statistics.fmean(top), statistics.fmean(rnd)
    se = math.sqrt(statistics.variance(top) / len(top) + statistics.variance(rnd) / len(rnd))
    z = (mt - mr) / se if se else 0.0
    p = 1 - statistics.NormalDist().cdf(z)
    return {'mean_top': mt, 'mean_random': mr, 'z': z, 'p': p, 'passed': p < 0.05}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--season', required=True)
    ap.add_argument('--random', type=int, default=300)
    ap.add_argument('--top', type=int, default=50)
    ap.add_argument('--seed', type=int, default=2026)
    args = ap.parse_args()

    from dotenv import load_dotenv
    load_dotenv()
    from scripts.fpl_api_client import FPLAPIClient
    from services.report_card_loader import ReportCardError, get_season_cards

    client = FPLAPIClient()
    boot = client.get_bootstrap_static()
    rng = random.Random(args.seed)

    top_ids = []
    page = 1
    while len(top_ids) < args.top:
        standings = client.get_league_standings(314, page) or {}
        top_ids += [r['entry'] for r in standings.get('standings', {}).get('results', [])]
        page += 1
    top_ids = rng.sample(top_ids[:1000], args.top) if len(top_ids) > args.top else top_ids

    def grade(ids):
        per_gw, season_totals = {'decisions': [], 'luck': []}, []
        for team_id in ids:
            try:
                cards = get_season_cards(team_id, args.season, boot, client)
            except ReportCardError:
                continue
            graded = [c['result'] for c in cards.values() if c.get('status') == 'graded']
            if not graded:
                continue
            per_gw['decisions'] += [r['decisions_xp'] for r in graded]
            per_gw['luck'] += [r['luck_pts'] for r in graded]
            season_totals.append(statistics.fmean(r['decisions_xp'] for r in graded))
        return per_gw, season_totals

    rnd_ids = []
    total = int(boot.get('total_players') or 10_000_000)
    while len(rnd_ids) < args.random:
        rnd_ids.append(rng.randint(1, total))
    rnd_gw, rnd_season = grade(rnd_ids)
    top_gw, top_season = grade(top_ids)

    dec = cutoffs_from(rnd_gw['decisions'])
    luck = cutoffs_from(rnd_gw['luck'])
    test = skill_test(top_season, rnd_season)
    print(f"""# Report card calibration (grading_version = 1)

Season {args.season}. Random managers graded: {len(rnd_season)}; top-1k: {len(top_season)}.
Gameweeks graded: {len(rnd_gw['decisions'])} (random sample; cutoffs come from these).

## Cutoffs
- decisions: {dec}
- luck: {luck}

## Skill check (one-sided, mean per-GW decisions_xp)
- top: {test['mean_top']:.2f}, random: {test['mean_random']:.2f}, z = {test['z']:.2f}, p = {test['p']:.4f}
- **{'PASS' if test['passed'] else 'FAIL — do not launch; rethink grading'}**
""")


if __name__ == '__main__':
    main()
```

Cutoffs come from the random sample only, because that's the population the letters describe. The season comparison uses each manager's mean per-GW decisions (not the sum), so managers who joined late aren't penalised for fewer weeks.

- [ ] **Step 4: Run to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_calibrate_report_card.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add scripts/calibrate_report_card.py tests/test_calibrate_report_card.py
git commit -m "Add report card calibration script"
```

- [ ] **Step 6: Run the calibration** (writes v0 cache rows to prod DB; ~350 managers × ~10 requests × 0.5 s ≈ 30 min; needs the user's go-ahead; run in the background)

Run: `.venv/bin/python scripts/calibrate_report_card.py --season 2026-27 > /private/tmp/claude-501/-Users-gg-projects-fanap/7e382102-f334-43e0-8966-561654174988/scratchpad/calibration.md`
Expected: the markdown summary. **If the skill check is FAIL, stop and report to the user; do not do Step 7.**

- [ ] **Step 7: Record version 1**

Copy the summary into `docs/report_card_calibration.md`. In `services/report_card.py` set `GRADING_VERSION = 1` and replace `CUTOFFS` with the printed lists (keep the `('A+', x), …, ('D', x)` form; the existing `test_default_cutoffs_are_well_formed` checks it). Update the comment above `GRADING_VERSION` to point at the doc.

Run: `.venv/bin/python -m pytest tests/test_report_card.py -q`
Expected: PASS

```bash
git add services/report_card.py docs/report_card_calibration.md
git commit -m "Calibrate report card cutoffs (grading_version 1)"
```

---

### Task 9: Flag-gated entry points

**Files:**
- Modify: `templates/landing.html` (hero CTA area), `templates/gw_recap.html` (below the page header)
- Test: `tests/test_report_card_routes.py` (append)

**Interfaces:**
- Consumes: `report_card_enabled` template variable (Task 7's context processor; available on every page because it's registered with `app_context_processor`).

Note: PR #79 (open) edits `templates/landing.html`. Rebase this branch on `main` after #79 merges before this task, or place the link where #79 doesn't touch to avoid a conflict.

- [ ] **Step 1: Write the failing tests**

```python
def test_landing_links_report_card_only_when_enabled(client, monkeypatch):
    assert b'/report-card' in client.get('/').data
    monkeypatch.delenv('REPORT_CARD_ENABLED')
    assert b'/report-card' not in client.get('/').data
```

If `/` redirects logged-out users or needs DB, use whichever route renders `landing.html` (check `flask_app.py` for the landing endpoint) and monkeypatch its DB calls the same way existing landing tests do.

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_report_card_routes.py -q -k landing`
Expected: FAIL (no link yet)

- [ ] **Step 3: Add the links**

In `templates/landing.html`, next to the hero's primary CTA:
```html
{% if report_card_enabled %}
<a href="{{ url_for('report_card.lookup') }}" class="inline-flex items-center gap-2 px-5 py-3 rounded-lg border border-primary text-white font-bold hover:bg-primary/20">
    Grade my gameweek free →
</a>
{% endif %}
```

In `templates/gw_recap.html`, directly after the page-header `</div>`:
```html
{% if report_card_enabled %}
<a href="{{ url_for('report_card.lookup') }}" class="block mb-6 p-4 rounded-xl border border-primary/40 bg-primary/10 text-white hover:bg-primary/20">
    <strong>Were your GW{{ gw }} calls good, or just lucky?</strong>
    <span class="text-gray-300">Get your decision report card →</span>
</a>
{% endif %}
```

- [ ] **Step 4: Run to verify it passes, then the whole suite in the background**

Run: `.venv/bin/python -m pytest tests/test_report_card_routes.py -q`
Expected: PASS
Run (background): `.venv/bin/python -m pytest -q`
Expected: all pass (same skips as on `main`).

- [ ] **Step 5: Commit**

```bash
git add templates/landing.html templates/gw_recap.html tests/test_report_card_routes.py
git commit -m "Link the report card from landing and GW recap when enabled"
```

---

## Launch (after the plan; not code tasks)

1. Push the branch and open the PR (user's go-ahead).
   Deviation from spec §8: the GW8 reconstruction check runs live in Task 5 Step 7 rather than as a test on recorded data (recording ~700 player histories into the repo isn't worth it for a one-off gate).
2. Set `REPORT_CARD_ENABLED=1` on Render once the service is restored (Render suspension blocks this step only).
3. Twitter autopilot "Grade your gameweek" post (spec §9.5): draft separately once live.
4. Update the `report_card.md` memory with the gate numbers, calibration result and launch date.
