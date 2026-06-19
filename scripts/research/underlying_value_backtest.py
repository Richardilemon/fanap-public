"""
scripts/research/underlying_value_backtest.py — do underlying (expected) metrics
forward-predict a player's value better than raw output?

This is the *valuation* counterpart to fbref_feature_backtest.py. That one asked
"do advanced stats improve a single gameweek's point prediction?" (answer: no).
This asks the question advanced data is actually supposed to win: **over a season,
does a player's early underlying profile (xG, xA, big chances, threat) predict
their later-season scoring better than their early raw output (goals, assists,
points) alone?** That's the "buy xG, not goals" thesis — and it's the signal a
watch-list / transfer-ranking product lives or dies on.

Crucially this needs **no scraping and no name-matching**: `player_gameweek_stats`
already stores per-GW `expected_goals`, `expected_assists`,
`expected_goal_involvements`, `big_chances_created`, `key_passes`, `threat`,
`creativity` — the Opta underlying data we already own. FBref/Understat add
breadth (npxG, SCA) but if our *own* expected data doesn't forward-predict value,
the scraped stuff almost certainly won't either.

Method (forward-looking, no leakage)
------------------------------------
- Split a full season at --split-gw (default 19) into period A (early) and B (late).
- Target: points-per-90 in period B (the "future").
- Baseline features: period-A *raw output* rates (pts/90, goals/90, assists/90),
  minutes, price, position — naive extrapolation.
- Enriched: baseline + period-A *underlying* rates (xG/90, xA/90, xGI/90, big
  chances/90, key passes/90, threat/90, creativity/90).
- KFold across players. Report MAE **and Spearman rank correlation** (ranking is
  what valuation cares about), baseline vs enriched, plus permutation importance.

Usage
-----
    python scripts/research/underlying_value_backtest.py
    python scripts/research/underlying_value_backtest.py --season 2024-25 --split-gw 19
    python scripts/research/underlying_value_backtest.py --min-minutes-a 360 --min-minutes-b 540
"""
import os
import sys
import argparse
import logging
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from scripts.utils.infer_season import infer_season, SEASONS  # noqa: E402
from services.db import execute  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger("underlying_value")
logger.handlers = [logging.StreamHandler(sys.stdout)]
logger.setLevel(logging.INFO)
logger.propagate = False

# Period-A underlying features (the thing under test) and the raw-output baseline.
# All are season-A totals → divided by (minutes_a / 90) into per-90 rates below.
UNDERLYING_COLS = ["xg", "xa", "xgi", "bcc", "kp", "threat", "creativity"]
RAW_OUTPUT_COLS = ["pts", "goals", "assists"]


def load_period_aggregates(season: str, split_gw: int):
    """Per-player period-A / period-B aggregates from player_gameweek_stats."""
    rows = execute(
        """
        SELECT
            player_name,
            SUM(minutes)        FILTER (WHERE gameweek <= %(s)s) AS min_a,
            SUM(total_points)   FILTER (WHERE gameweek <= %(s)s) AS pts_a,
            SUM(goals_scored)   FILTER (WHERE gameweek <= %(s)s) AS goals_a,
            SUM(assists)        FILTER (WHERE gameweek <= %(s)s) AS assists_a,
            SUM(expected_goals) FILTER (WHERE gameweek <= %(s)s) AS xg_a,
            SUM(expected_assists) FILTER (WHERE gameweek <= %(s)s) AS xa_a,
            SUM(expected_goal_involvements) FILTER (WHERE gameweek <= %(s)s) AS xgi_a,
            SUM(big_chances_created) FILTER (WHERE gameweek <= %(s)s) AS bcc_a,
            SUM(key_passes)     FILTER (WHERE gameweek <= %(s)s) AS kp_a,
            SUM(threat)         FILTER (WHERE gameweek <= %(s)s) AS threat_a,
            SUM(creativity)     FILTER (WHERE gameweek <= %(s)s) AS creativity_a,
            AVG(value)          FILTER (WHERE gameweek <= %(s)s) AS value_a,
            SUM(minutes)        FILTER (WHERE gameweek > %(s)s) AS min_b,
            SUM(total_points)   FILTER (WHERE gameweek > %(s)s) AS pts_b
        FROM player_gameweek_stats
        WHERE season = %(season)s
        GROUP BY player_name
        """,
        {"s": split_gw, "season": season},
    )
    logger.info("Aggregated %d players for %s (split at GW%d)", len(rows), season, split_gw)
    return rows


def load_positions():
    """Map full player name → position from the players table (best-effort)."""
    rows = execute(
        "SELECT LOWER(TRIM(first_name || ' ' || second_name)) AS fullname, position FROM players")
    return {r["fullname"]: r["position"] for r in rows if r["fullname"]}


def build_frame(rows, positions, min_minutes_a, min_minutes_b):
    import pandas as pd

    pos_ord = {"GKP": 0, "DEF": 1, "MID": 2, "FWD": 3}
    records = []
    for r in rows:
        min_a = float(r["min_a"] or 0)
        min_b = float(r["min_b"] or 0)
        if min_a < min_minutes_a or min_b < min_minutes_b:
            continue
        ninety_a = min_a / 90.0
        rec = {
            "player_name": r["player_name"],
            "minutes_a": min_a,
            "value_a": float(r["value_a"] or 0),
            "position_ord": pos_ord.get(positions.get(r["player_name"].strip().lower()), -1),
            "target_ppg90_b": float(r["pts_b"] or 0) / (min_b / 90.0),
        }
        for c in RAW_OUTPUT_COLS:
            rec[f"{c}90_a"] = float(r[f"{c}_a"] or 0) / ninety_a
        for c in UNDERLYING_COLS:
            rec[f"{c}90_a"] = float(r[f"{c}_a"] or 0) / ninety_a
        records.append(rec)

    df = pd.DataFrame.from_records(records)
    logger.info("Kept %d players after minutes filter (A≥%d, B≥%d)",
                len(df), min_minutes_a, min_minutes_b)
    return df


def run(df):
    import numpy as np
    from sklearn.ensemble import HistGradientBoostingRegressor
    from sklearn.model_selection import KFold
    from sklearn.metrics import mean_absolute_error
    from sklearn.inspection import permutation_importance
    from scipy.stats import spearmanr

    baseline_cols = [f"{c}90_a" for c in RAW_OUTPUT_COLS] + \
        ["minutes_a", "value_a", "position_ord"]
    enriched_cols = baseline_cols + [f"{c}90_a" for c in UNDERLYING_COLS]

    y = df["target_ppg90_b"].values
    kf = KFold(n_splits=5, shuffle=True, random_state=42)

    def cv(cols):
        maes, preds = [], np.zeros(len(df))
        for tr, te in kf.split(df):
            m = HistGradientBoostingRegressor(
                max_iter=400, learning_rate=0.05, max_depth=3, random_state=42)
            m.fit(df.iloc[tr][cols], y[tr])
            p = m.predict(df.iloc[te][cols])
            preds[te] = p
            maes.append(mean_absolute_error(y[te], p))
        rho = spearmanr(y, preds).correlation  # out-of-fold rank correlation
        return float(np.mean(maes)), float(np.std(maes)), float(rho)

    base_mae, base_sd, base_rho = cv(baseline_cols)
    enr_mae, enr_sd, enr_rho = cv(enriched_cols)

    logger.info("\n=== Forward valuation backtest: predict period-B points/90 ===")
    logger.info("Players: %d   target: points/90 in late season", len(df))
    logger.info("%-34s  MAE            Spearman ρ", "")
    logger.info("Baseline (raw output rates)        : %.3f ± %.3f    %.3f",
                base_mae, base_sd, base_rho)
    logger.info("Enriched (+ underlying xG/xA/…)     : %.3f ± %.3f    %.3f",
                enr_mae, enr_sd, enr_rho)
    d_mae = base_mae - enr_mae
    d_rho = enr_rho - base_rho
    verdict = ("underlying HELPS" if (d_mae > enr_sd or d_rho > 0.02)
               else "no meaningful lift")
    logger.info("Δ: %+.3f MAE, %+.3f ρ  → %s", d_mae, d_rho, verdict)

    tr, te = next(iter(kf.split(df)))
    m = HistGradientBoostingRegressor(
        max_iter=400, learning_rate=0.05, max_depth=3, random_state=42)
    m.fit(df.iloc[tr][enriched_cols], y[tr])
    imp = permutation_importance(
        m, df.iloc[te][enriched_cols], y[te],
        n_repeats=10, random_state=42, scoring="neg_mean_absolute_error")
    ranked = sorted(zip(enriched_cols, imp.importances_mean), key=lambda x: -x[1])
    underlying = {f"{c}90_a" for c in UNDERLYING_COLS}
    logger.info("\n=== Feature importance (permutation, Δ MAE when shuffled) ===")
    for name, score in ranked:
        tag = "  [underlying]" if name in underlying else ""
        logger.info("  %-16s %+.4f%s", name, score, tag)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    default_season = SEASONS[SEASONS.index(infer_season()) - 1]
    parser.add_argument("--season", default=default_season)
    parser.add_argument("--split-gw", type=int, default=19,
                        help="Boundary between early (A) and late (B) season")
    parser.add_argument("--min-minutes-a", type=int, default=270,
                        help="Drop players below this many early-season minutes")
    parser.add_argument("--min-minutes-b", type=int, default=450,
                        help="Drop players below this many late-season minutes")
    args = parser.parse_args()

    if args.season not in SEASONS:
        logger.error("Unknown season %s", args.season)
        sys.exit(1)

    rows = load_period_aggregates(args.season, args.split_gw)
    if not rows:
        logger.error("No player_gameweek_stats for %s", args.season)
        sys.exit(1)
    positions = load_positions()
    df = build_frame(rows, positions, args.min_minutes_a, args.min_minutes_b)
    if len(df) < 50:
        logger.error("Only %d players survived filters — too few to trust. "
                     "Loosen --min-minutes-*.", len(df))
        sys.exit(1)
    run(df)


if __name__ == "__main__":
    main()
