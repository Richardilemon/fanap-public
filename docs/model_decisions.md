# Model decision log

Fanap says it grades itself in public. This log is where that becomes real for
the prediction model: every change to the model that drives public features is
recorded here, with the evidence, **before** the data that will judge it exists.

## Rules

1. **Append only.** Entries are never edited after the fact. Corrections are new
   entries that point at the old one.
2. **Rules before data.** A challenger's promotion rule is written here before
   its first gameweek is scored. Results never change the rule they are judged by.
3. **Frozen methods.** Each captured model has a fixed `prediction_method` name
   (e.g. `xg_minutes_v1`). Changing its formula means a new name (`_v2`) and a new
   evaluation window, never a silent edit.
4. **Deadline-frozen evidence only.** Only predictions saved before the deadline
   count. Rebuilt predictions (`*_reconstructed`) can be shown, labelled, but never
   decide a promotion.
5. **Failures are recorded too.** A challenger that loses stays in this log.

## Current state

| Role | `prediction_method` | Since | Notes |
|---|---|---|---|
| Champion (live) | `ppg_x_fdr` | 2025-26 | Form × fixture difficulty × price tier; FDR multipliers recalibrated by bias. |
| Rebuilt (card only) | `ppg_x_fdr_reconstructed` | 2026-10-30 | 2026-27 GW2 only; labelled on the report card. |

## Scoreboard

Filled in by `scripts/compare_models.py` once challengers are scored (see D3).

| GW | Champion MAE | Challengers | Notes |
|---|---|---|---|
| — | — | — | No challenger gameweeks scored yet. |

---

## Decisions

### D1 — 2026-10-31 — Report card: no decisions grade

**Decision.** The report card stops grading a manager's decisions with a letter.
It shows luck (actual vs expected points) and a "You vs fanap" score of the calls
where the manager and the model disagreed.

**Evidence.** The launch rule was: managers sampled from the overall top 1,000
must score better on decisions than random managers who made transfers
(one-sided Welch test, p < 0.05). It failed three times:

| Run | xP used | Top vs random, decisions per GW | p |
|---|---|---|---|
| Calibration (298 random, 50 top, GW2–8) | `ppg_x_fdr` | −1.04 vs −0.69 | 0.80 |
| Round 1 experiment (same sample) | xG/xA + minutes | −0.31 vs −0.79 | 0.061 |
| Round 2, rules fixed beforehand, fresh sample (seed 2027) | xG/xA + minutes, rescaled, 3-GW transfers, no captain | +1.51 vs +6.27 | ≈ 1.0 |

With hindsight (actual points as the "xP") the same test separates the groups at
p < 0.000001, so seven gameweeks is enough data: the benchmark is the problem.
Grading against a model measures agreement with the model, and random managers'
form-chasing agrees with form-based models.

**What would reverse it.** A promoted model that passes the same top-vs-random
test on a fresh sample. The decisions grade can then come back as a new
grading version.

### D2 — 2026-10-31 — Improve the model by champion and challengers

**Decision.** New models run in the shadow of the live one: each saves its own
predictions before every deadline under its own `prediction_method`, all are
scored against the same actual points, and a challenger replaces the champion
only by the rule written for it in advance. Every promotion is announced.

**Why.** The existing loop (`recalibrate_multipliers`) only nudges three FDR
multipliers by ±0.02. It cannot fix what the model doesn't know. The round 1
experiment showed where the gains are:

| Lever | Evidence (owned players, GW2–8) |
|---|---|
| xG/xA per 90 instead of recent points | MAE 2.31 vs 2.79 (−17%), correlation 0.23 vs 0.18 |
| Expected minutes (last 4 matches) | Most large transfer swings came from players who had stopped playing |
| Last season as a prior | Early-season rates from 2–7 matches are noise; both models chased it |
| Bias correction | The xG model ran ~0.7 points per player low |

Every gameweek without a shadow capture is evidence lost for good, so capture
starts before the models are polished.

### D3 — PROPOSED, awaiting approval — First challengers and their promotion rule

_Status: proposed 2026-10-31. Becomes binding when approved and merged, before
GW10's deadline._

**Challengers (capture from GW10):**

| `prediction_method` | What | Eligible for promotion |
|---|---|---|
| `xg_minutes_v1` | Formula from the round 1 experiment, unchanged: shrunk xG/xA per 90, expected minutes and start rate from the last 4 matches, opponent-adjusted from team xG for/against, clean sheets, bonus and defensive-contribution rates. | Yes |
| `fpl_ep_next` | FPL's own `ep_next` from bootstrap, as published at the deadline. | No: benchmark only. It isn't fanap's model, but if fanap can't beat it, that is worth knowing. |

**Scoring.** After each gameweek is final, every method (champion included) is
scored against FPL's `event/{gw}/live` points, keyed by player id. Predictions are
compared the way the report card uses them: `predicted × chance_of_playing / 100`
for fanap's models, raw for `fpl_ep_next` (FPL already includes availability).

**Promotion rule.** Evaluation window: GW10–GW15, deadline-frozen captures only.
`xg_minutes_v1` replaces `ppg_x_fdr` as champion if all three hold:

1. Over all player-gameweeks where the player played (minutes > 0) and both
   methods have a prediction, its mean absolute error is lower, one-sided
   paired test on per-row error differences, p < 0.05.
2. It has the lower MAE in at least 4 of the 6 gameweeks.
3. Captain pick: averaged over the 6 gameweeks, the actual points of its top
   predicted player are not more than 1.0 below the champion's top pick.

If a gameweek is missing for either method (capture failed or late), the window
extends by one gameweek, up to GW17. If the rule isn't met by then, the
challenger is recorded as failed and stays a challenger.

**Not in scope of D3:** switching the public pages to a new champion (that is a
separate change once a promotion happens), and the last-season prior (next
challenger, its own entry).

### D4 — 2026-10-31 — D3 approved as written

D3 was approved without changes on 2026-10-31, before any challenger
gameweek existed. It binds from GW10 (deadline 2026-11-06 18:30 UTC) once this
branch is merged.

Implementation: `services/xp_models.py` (models and scoring rules),
`intel/gw_tracking.py` (capture before the deadline, scoring after the GW),
`model_scores` table, `scripts/compare_models.py` (scoreboard and verdict).
`xg_minutes_v1` reproduces the experiment's predictions exactly for GW5 and
GW8 (659 and 668 players, largest difference 0.0000).

### D5 — 2026-10-31 — Decision Quality Score fails the skill check; landing copy changed

**Decision.** The Decision Quality Score (`services/decision_quality.py`) is no
longer presented as telling a manager which transfers were smart. The landing
copy and marketing images describe it as a quick read on a move, not a verdict
on skill (#81).

**Evidence.** The same top-vs-random bar as D1, with the rule fixed before any
score was computed. The test ran the production `grade_transfer` code, unchanged,
on 8,963 GW2–8 transfers from both earlier samples:

| Sample | Top mean DQS | Random mean DQS | z | p |
|---|---|---|---|---|
| Pooled (gate) | 59.2 (n=100) | 62.4 (n=458) | −6.33 | 1.000 |
| Round 1 | 59.1 | 62.7 | −4.97 | 1.000 |
| Round 2 | 59.3 | 62.2 | −3.99 | 1.000 |

Top managers' transfers gained more points in that gameweek (+1.36 vs +0.80
per transfer), yet they score lower. Two components cause this:

- **Form change (30%):** it rewards chasing form.
- **Timing (15%):** it penalises the late, team-news moves that top managers make
  (44% of their transfers fall in the last 24 hours, vs 34% for random managers).

On a single transfer the score is weakly predictive: Spearman +0.13 against
actual points, in minus out. Full write-up: `docs/decision_quality_check.md`.

**Not changed.** The score's formula. Its ownership input reads the latest
snapshot, not the one at the deadline, a hindsight leak to fix before any re-test.

**What would reverse it.** A revised score, under a new name, that passes the
same test on a fresh sample.

### D6 — PROPOSED, awaiting approval — Challenger `xg_minutes_v2`: last-season prior

_Status: proposed 2026-12-13. Becomes binding when approved and merged, before
GW16's deadline (2026-12-19 11:00 UTC). If it misses that deadline, the window
starts at the first gameweek captured after the merge._

This entry does not change D3. `xg_minutes_v1` is judged by D3's rule, and its
verdict gets its own entry once GW15 is scored.

**Why.** GW10–14 of the D3 window (GW15 not yet scored):

| | `ppg_x_fdr` | `xg_minutes_v1` |
|---|---|---|
| MAE, players who played (mean of GW MAEs) | 2.26 | 2.03 |
| Gameweeks with the lower MAE | 0/5 | 5/5 |
| Top predicted player, actual points per GW | 7.0 | 3.0 |
| Top 5 predicted players, mean actual points per GW | 4.76 | 4.92 |
| Top 10 predicted players, mean actual points per GW | 4.16 | 5.22 |

`xg_minutes_v1` is more accurate overall and picks better players across its top
5 and top 10, but its single top pick lost by 4 points per gameweek.
**Early-season rates are noise** (D2): per-90 rates from 10–14 matches still
swing on a few games. A last-season prior reorders players, so it can change
who is top.

**Formula.** `xg_minutes_v1` unchanged except the prior on xG per 90, xA per
90 and bonus per 90: the player's most recent Premier League season from
element-summary `history_past` (2025/26), weighted as 900 minutes, when that
season has at least 900 minutes. Otherwise (fewer minutes, promoted club, signed
from abroad) v1's positional prior at 270 minutes applies, and bonus keeps v1's
zero prior. Minutes, start rate and defensive contributions are unchanged.

**No bias correction (changed before approval, 2026-12-13).** The first draft
also multiplied predictions by a constant fitted to remove v1's 0.65-point
under-prediction. Checked on v2 rebuilt for GW10–14 (labelled
`xg_minutes_v2_reconstructed`, evidence only, rule 4), it makes v2 worse:

| v2 scaled by | MAE, players who played | Bias |
|---|---|---|
| 1.0 (no correction) | 2.029 | −0.67 |
| 1.1 | 2.079 | −0.44 |
| 1.294 (zero bias) | 2.220 | 0.00 |
| v1, for comparison | 2.023 | −0.65 |

FPL points are skewed: over those 1,552 player-gameweeks the mean was 2.94 and
the median 2.0. Absolute error is smallest near the median, so a model judged on
it should run below the mean. Scaling below 1.0 lowers MAE further (1.98 at 0.8)
only by shrinking predictions, which improves the score without improving the
model, so that isn't done either. The rebuild is faithful: rebuilt v1 matches
the v1 predictions saved before those deadlines on all 3,368 rows. Reproduce
with `scripts/check_xg_v2_rebuild.py --season 2026-27 --gws 10-14`.

What the rebuild says about the prior itself, for the record and not as
evidence for promotion: MAE about level with v1 (2.029 vs 2.023), top 5 picks
5.00 vs 4.92 points, top pick 4.0 vs 3.0. The prior is expected to matter most
early in a season, so a mid-season window is a hard test for it.

**Promotion rule.** Evaluation window: GW16–GW21, deadline-frozen captures
only, extended by one gameweek per missing gameweek up to GW23.
`xg_minutes_v2` replaces `ppg_x_fdr` as champion if all three hold:

1. Lower MAE over players who played and have both predictions, one-sided paired
   test on per-row error differences, p < 0.05 (as D3).
2. Lower MAE in at least 4 of the 6 gameweeks (as D3).
3. **Top 5 picks:** averaged over the window, the mean actual points of its five
   highest-predicted players are not more than 0.5 below the champion's.

Reported, not binding: the single top pick (D3's measure), v2 against v1, and
v2 against `fpl_ep_next`.

**Why condition 3 changes from D3.** D3's captain measure uses one player per
gameweek. Over GW10–14 the per-gameweek difference between the two top picks had
a standard deviation of about 6 points, so the mean of six such differences has
a standard error of about 2.4 points. A 1.0-point tolerance sits well inside that
noise. Five players per gameweek still measure the top of the ranking, which is
what captain and transfer picks use, with much less noise.

Disclosure: this measure was chosen after seeing GW10–14, where the xG model
does better on its top 5 and top 10 than on its top 1. That favours the xG
family, so it is stated here. It is fixed now, before any v2 data exists, and
applies to v2 and later challengers only. It does not rescue v1.

**Keep running.** `xg_minutes_v1` and `fpl_ep_next` stay captured and scored,
unchanged.

**Not in scope of D6:** switching the public pages to a new champion, and
bringing back the report card's decisions grade (D1 says what that needs).

### D7 — 2026-12-13 — D6 approved, without the bias correction

D6 was approved on 2026-12-13 in its revised form: last-season prior only, no
bias correction. It binds from GW16 (deadline 2026-12-19 11:00 UTC) once this
branch is merged. If the merge misses that deadline, the window starts at the
first gameweek captured after it.

Implementation: `services/xp_models.py` (`xg_minutes_v2`; v1 unchanged),
`intel/gw_tracking.py` (captured with the other challengers before each
deadline, sharing one element-summary fetch with v1), `scripts/compare_models.py`
(`RULE_D6`: GW16–21, top 5 picks, 0.5-point tolerance).
