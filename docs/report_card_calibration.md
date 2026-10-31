# Report card calibration

## grading_version 1 (2026-10-31): luck bands, no decisions grade

The card shows **luck** (actual minus expected points) as one of five bands, and
**You vs fanap**: every captain pick and transfer where the manager went against
fanap's deadline prediction, won by whoever the actual points favoured. It does
not grade decisions.

Luck bands, from 1,939 gameweeks of 298 random managers (2026-27 GW2–8, seed 2026,
run 2026-10-30; luck is defined the same way in versions 0 and 1):

| Band | Luck points vs expected | Share of gameweeks |
|---|---|---|
| Very lucky | +9.89 or more | 10% |
| Lucky | +1.16 to +9.89 | 25% |
| About fair | −3.81 to +1.16 | 30% |
| Unlucky | −13.39 to −3.81 | 25% |
| Very unlucky | below −13.39 | 10% |

## Why there is no decisions grade

Version 0 graded decisions (captain gap plus transfer xP gain, minus hits) with
letters. Its launch rule: managers sampled from the overall top 1,000 must score
better on decisions than random managers who made transfers (one-sided Welch
test, p < 0.05). It failed every time:

| Run | xP used | Top vs random, decisions per GW | p |
|---|---|---|---|
| Calibration, 2026-10-30 (298 random, 50 top, GW2–8) | fanap's `ppg_x_fdr` | −1.04 vs −0.69 | 0.80 |
| Experiment round 1, same sample | xG/xA + expected minutes | −0.31 vs −0.79 | 0.061 |
| Round 2, rules fixed in advance, fresh sample (seed 2027) | xG/xA + minutes, rescaled; transfers over 3 GWs; captain excluded | +1.51 vs +6.27 | ≈ 1.0 |

With actual points standing in for xP (hindsight), the same test separates the
groups at p < 0.000001, so seven gameweeks is enough data. The benchmark is the
problem: grading against a model measures agreement with the model, and random
managers' form-chasing agrees with form-based models. Top managers also had
far more "luck" (+5.23 vs −1.89 per GW), which a decisions grade would have
told them was luck.

The decisions grade can come back as a new grading version only if a promoted
model passes the same test on a fresh sample (docs/model_decisions.md, D1).
