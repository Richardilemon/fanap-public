# scripts/research/

Throwaway-friendly experiments that don't ship with the web app. Each one should
answer a yes/no question cheaply before we commit to a feature.

## fbref_feature_backtest.py

**Question:** do FBref (StatsBomb-powered) advanced metrics — npxG, xAG,
shot/goal-creating actions, progressive passes/carries, dead-ball involvement —
measurably improve our per-gameweek points prediction over what the FPL API
already gives us?

It joins one PL season of FBref data to our existing `prediction_accuracy` rows
and runs a like-for-like cross-validated MAE comparison:

- **Incumbent** — the live `predicted_points` heuristic (reference line)
- **Baseline model** — cheap features only (predicted_points, FDR, price, position)
- **Enriched model** — baseline **+** FBref features, same GroupKFold-by-gameweek folds

If the enriched model beats the baseline by more than a fold's std-dev, the FBref
features are worth promoting into the live model; otherwise, drop them.

### Run

```bash
pip install -r scripts/research/requirements-research.txt
python scripts/research/fbref_feature_backtest.py            # previous completed season
python scripts/research/fbref_feature_backtest.py --season 2024-25
python scripts/research/fbref_feature_backtest.py --no-cache  # re-scrape FBref
```

Needs `DATABASE_URL` in the environment (read from `.env`).

### Reading the output

1. **Name-match coverage** — printed first. FBref↔FPL name matching is the biggest
   risk; if coverage is low (< ~85%), fix matching before trusting the MAE.
2. **MAE table + verdict** — `FBref HELPS` / `no meaningful lift` / `FBref HURTS`.
3. **Permutation importance** — which features (FBref ones tagged `[FBref]`)
   actually moved the needle. This is the shortlist to promote.

### Caveats

- FBref is **scraped** (no official API), rate-limited, and against their ToS for
  heavy use. We cache to `scripts/research/.cache/*.parquet` — never call this on
  a request path.
- Per-90 normalization damps low-minute noise.
- This is a first-pass model (HistGradientBoosting, light tuning). It's meant to
  detect *signal*, not to be the production predictor.

**Finding (2026-06):** FBref returns `403` (Cloudflare). With Understat as the
source, advanced features gave **no lift** for per-GW prediction (1.972 MAE with
or without them) — `predicted_points` dominates.

## underlying_value_backtest.py

**Question:** the per-GW test asks the wrong thing of advanced data. This asks the
right one: over a season, do a player's **early-season underlying metrics**
(xG, xA, xGI, big chances, threat) forward-predict their **late-season scoring**
better than their early **raw output** (goals, assists, points)? That's the
"buy xG, not goals" thesis — the signal a watch-list / transfer-ranking lives on.

Needs **no scraping and no name-matching**: `player_gameweek_stats` already stores
per-GW Opta expected metrics. Splits the season at `--split-gw`, predicts period-B
points/90, compares baseline (raw output) vs enriched (+ underlying), reporting
MAE **and Spearman ρ** (ranking is what valuation cares about).

```bash
python scripts/research/underlying_value_backtest.py --season 2025-26 --split-gw 19
python scripts/research/underlying_value_backtest.py --min-minutes-a 360 --min-minutes-b 540
```

**Finding (2026-06):** real but **modest and inconsistent** — 2 of 3 seasons show a
small ranking lift (Δρ +0.03–0.07), one shows none. Top signal is **xGI/90**;
naive points-extrapolation is near-useless. Takeaway: use xGI/90 as a valuation
signal, but don't scrape FBref/Opta for it — the expected data is already in our DB.
