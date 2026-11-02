# Decision Quality Score: skill check (2026-10-31)

The landing page said the Decision Quality Score (`services/decision_quality.py`)
"shows you which transfers were smart". We tested it against the same bar the
report card's decisions grade failed (see `docs/report_card_calibration.md`).

## Rule (written before any score was computed)

- Production `grade_transfer`, unchanged, fed from production data: `ppg_x_fdr`
  snapshots per GW, the latest ownership row per player (as production reads it),
  and hours before the deadline from each transfer's FPL timestamp.
- Every GW2–8 transfer counts, as in production.
- Sample: both earlier calibration samples, neither ever used to tune the score.
  Round 1 is seed 2026, round 2 is seed 2027. Each has 50 managers from the
  overall top 1,000 and up to 300 random managers.
- Gate: a manager's score is their mean DQS. Top must beat random with a one-sided
  Welch test, p < 0.05, pooled. The direction must also hold in each sample.
- Secondary (reported only): rank correlation between the score and the transfer's
  actual points, in minus out, in that gameweek.

## Result: FAIL

| Sample | Top (n) | Random (n) | z | p |
|---|---|---|---|---|
| Pooled (gate) | 59.2 (100) | 62.4 (458) | −6.33 | 1.000 |
| Round 1 | 59.1 (50) | 62.7 (217) | −4.97 | 1.000 |
| Round 2 | 59.3 (50) | 62.2 (241) | −3.99 | 1.000 |

The 8,963 graded transfers had a snapshot for 95% of players in and 92% of players out.

Top managers score lower, even though their transfers did better. They averaged
+1.36 points per transfer in that gameweek; random managers averaged +0.80.

| Component (weight) | Top | Random | Weighted gap |
|---|---|---|---|
| Form change (30%) | 52.3 | 60.8 | −2.57 |
| Timing (15%) | 59.4 | 66.1 | −1.02 |
| Fit (20%) | 58.9 | 62.2 | −0.66 |
| Fixture (25%) | 68.1 | 64.1 | +1.00 |
| Ownership trend (10%) | 55.4 | 51.8 | +0.36 |

Two parts of the score reward the wrong behaviour:

- **Form change.** The score rewards chasing form, which random managers do more.
- **Timing.** The score penalises late moves, but 44% of top managers' transfers
  came in the last 24 hours (34% for random managers). They wait for team news.

As a signal about a single transfer, the score is weak but real.

- **Correlation with the transfer's actual points:** Spearman +0.13 (n = 8,963).
  fanap's xP difference scores +0.08 on the transfers where both exist.
- **Points by label:** the labels are ordered. Each label's mean actual points, in minus out:

  | Label | Mean points |
  |---|---|
  | Good Process | +2.23 |
  | Calculated Bet | +1.42 |
  | Reactive Move | +0.33 |
  | Panic Move | +0.13 |

## Consequence

The landing copy no longer claims the score tells you which transfers were smart,
or that a good score with a bad outcome means "unlucky, not a mistake". It now
describes the score as a quick read on the move made from what was known before
it, not a verdict on skill.

The ownership-trend input reads the latest snapshot, not the one at the deadline.
That is a hindsight leak, small here because most players are neutral. Fix it
before any future re-test.
