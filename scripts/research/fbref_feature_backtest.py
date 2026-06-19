"""
scripts/research/fbref_feature_backtest.py — does FBref advanced data improve our
point predictions?

One-season experiment that answers a single question: if we add FBref
(StatsBomb-powered) advanced metrics — npxG, xAG, shot/goal-creating actions,
progressive passes/carries, dead-ball involvement — as features, does our
per-gameweek points-prediction MAE actually go down vs. the incumbent model?

It is a *scaffold*, not production: it pulls one season, caches it, joins it to
our existing `prediction_accuracy` rows, and runs a like-for-like cross-validated
MAE comparison (baseline features vs. baseline + FBref). If the lift is real,
promote the winning features into the live model; if not, we've spent an
afternoon instead of a refactor.

Design notes
------------
- Target + incumbent baseline already live in `prediction_accuracy`
  (actual_points, predicted_points). We bridge to a player NAME via
  `prediction_snapshots` (player_name = web_name) → `players` (full name), which
  is what we fuzzy-match against FBref. Name-matching is the #1 risk, so the
  script prints an explicit coverage report before it trusts any result.
- HistGradientBoostingRegressor handles NaNs natively, so unmatched players (no
  FBref row) don't need imputation — they just carry NaN FBref features and the
  model routes around them. This keeps the comparison honest.
- Folds are GroupKFold over gameweek, so one GW's rows never straddle train/test.

Usage
-----
    pip install -r scripts/research/requirements-research.txt
    python scripts/research/fbref_feature_backtest.py                 # previous completed season
    python scripts/research/fbref_feature_backtest.py --season 2024-25
    python scripts/research/fbref_feature_backtest.py --min-minutes 450 --no-cache

FBref is scraped (no official API) and rate-limited. Results are cached to
--cache-dir so reruns are free; never wire this into a request path.
"""
import os
import sys
import argparse
import logging
import unicodedata
import difflib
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
# soccerdata installs a RichHandler on the root logger that wraps our result
# tables to 80 cols — give our logger its own plain handler and stop propagation
# so the summary stays readable.
logger = logging.getLogger("fbref_backtest")
logger.handlers = [logging.StreamHandler(sys.stdout)]
logger.setLevel(logging.INFO)
logger.propagate = False

DEFAULT_CACHE_DIR = Path(__file__).parent / ".cache"

# Curated FBref features. Each entry: (output_name, stat_type, [candidate column
# leaf names], per90). We search candidates case-insensitively because FBref /
# soccerdata column labels drift between versions — see _pick().
#   npxG  = non-penalty xG (cleaner forward signal than raw xG, which we already have)
#   xAG   = expected assisted goals
#   SCA90 = shot-creating actions per 90 (leading indicator for assists)
#   GCA90 = goal-creating actions per 90
#   PrgP/PrgC = progressive passes / carries (rising involvement before output shows)
#   PassDead SCA = dead-ball shot-creating actions ≈ set-piece taker signal
FBREF_FEATURES = [
    ("npxg",          "standard",            ["npxG"],                 True),
    ("xag",           "standard",            ["xAG", "xA"],            True),
    ("prgp",          "standard",            ["PrgP"],                 True),
    ("prgc",          "standard",            ["PrgC"],                 True),
    ("sot",           "shooting",            ["SoT"],                  True),
    ("npxg_per_shot", "shooting",            ["npxG/Sh", "G/Sh"],     False),
    ("kp",            "passing",             ["KP"],                   True),
    ("sca90",         "goal_shot_creation",  ["SCA90"],               False),
    ("gca90",         "goal_shot_creation",  ["GCA90"],               False),
    ("sca_deadball",  "goal_shot_creation",  ["PassDead"],            True),
]

FBREF_STAT_TYPES = sorted({f[1] for f in FBREF_FEATURES})

# Understat features — the automated fallback. FBref blocks scraping (403 /
# Cloudflare), so Understat is the default source: free, shot-level, not blocked.
# Narrower than FBref (no SCA/GCA/progressive actions) but covers the highest-
# value signal — penalty-stripped expected metrics. Columns are flat & named, so
# no _pick() guessing needed. (output_name, understat_column, per90)
UNDERSTAT_FEATURES = [
    ("np_xg",        "np_xg",      True),
    ("xa",           "xa",         True),
    ("key_passes",   "key_passes", True),
    ("shots",        "shots",      True),
    ("xg_chain",     "xg_chain",   True),
    ("xg_buildup",   "xg_buildup", True),
    ("np_xg_per_shot", None,       False),  # derived: np_xg / shots
]


# ---------------------------------------------------------------------------
# Name normalization + matching (zero new deps: unicodedata + difflib)
# ---------------------------------------------------------------------------
def _normalize(name: str) -> str:
    """Lowercase, strip accents and punctuation → comparable key."""
    if not name:
        return ""
    name = unicodedata.normalize("NFKD", name)
    name = "".join(c for c in name if not unicodedata.combining(c))
    name = name.lower()
    return " ".join("".join(c for c in name if c.isalnum() or c.isspace()).split())


def match_players(fpl_rows, fbref_names):
    """
    Map each FPL full name → an FBref name.

    Three passes, cheapest first: exact normalized match, then 'first-initial +
    surname', then difflib fuzzy (cutoff 0.88). Returns {fpl_full_name: fbref_name}
    and prints a coverage report — if coverage is poor, every downstream number is
    suspect, so we surface it loudly.
    """
    fbref_norm = {}
    for fb in fbref_names:
        fbref_norm.setdefault(_normalize(fb), fb)

    def initial_surname(norm):
        parts = norm.split()
        return f"{parts[0][0]} {parts[-1]}" if len(parts) >= 2 else norm

    fbref_initial = {}
    for norm, fb in fbref_norm.items():
        fbref_initial.setdefault(initial_surname(norm), fb)

    norm_keys = list(fbref_norm.keys())
    mapping, unmatched = {}, []

    for full_name in {r["full_name"] for r in fpl_rows}:
        norm = _normalize(full_name)
        if norm in fbref_norm:
            mapping[full_name] = fbref_norm[norm]
            continue
        isur = initial_surname(norm)
        if isur in fbref_initial:
            mapping[full_name] = fbref_initial[isur]
            continue
        close = difflib.get_close_matches(norm, norm_keys, n=1, cutoff=0.88)
        if close:
            mapping[full_name] = fbref_norm[close[0]]
        else:
            unmatched.append(full_name)

    total = len({r["full_name"] for r in fpl_rows})
    matched = len(mapping)
    logger.info("\n=== Name-match coverage ===")
    logger.info("Matched %d / %d FPL players (%.0f%%) to the advanced-data source",
                matched, total, 100 * matched / total if total else 0)
    if unmatched:
        sample = ", ".join(sorted(unmatched)[:15])
        logger.info("Unmatched sample: %s%s", sample,
                    " …" if len(unmatched) > 15 else "")
    return mapping


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------
def load_fpl_dataset(season: str):
    """
    One row per scored (player, gameweek): the target (actual_points), the
    incumbent prediction (predicted_points), the cheap baseline features, and the
    player's full name for FBref matching.
    """
    rows = execute(
        """
        SELECT DISTINCT ON (pa.season, pa.gameweek, pa.player_id)
            pa.gameweek,
            pa.player_id,
            pa.position,
            pa.price_tier,
            pa.fixture_fdr,
            pa.predicted_points::float8 AS predicted_points,
            pa.actual_points::float8    AS actual_points,
            TRIM(p.first_name || ' ' || p.second_name) AS full_name
        FROM prediction_accuracy pa
        JOIN prediction_snapshots ps
          ON ps.season = pa.season AND ps.gameweek = pa.gameweek
         AND ps.player_id = pa.player_id AND ps.prediction_method = 'ppg_x_fdr'
        JOIN players p
          ON LOWER(TRIM(p.web_name)) = LOWER(TRIM(ps.player_name))
        WHERE pa.season = %s
        ORDER BY pa.season, pa.gameweek, pa.player_id
        """,
        (season,),
    )
    logger.info("Loaded %d scored player-GW rows for %s", len(rows), season)
    return rows


def _pick(df, candidates):
    """
    Return the first column whose flattened label matches any candidate
    (case-insensitive substring), else None. Defends against FBref/soccerdata
    column-label drift.
    """
    flat = {col: " ".join(str(p) for p in col).lower() if isinstance(col, tuple)
            else str(col).lower() for col in df.columns}
    for cand in candidates:
        c = cand.lower()
        for col, label in flat.items():
            if c in label:
                return col
    return None


def load_fbref_features(season: str, cache_dir: Path, use_cache: bool):
    """
    Pull the curated FBref features for one PL season via soccerdata, normalized
    per-90 where appropriate. Cached to parquet so reruns don't re-scrape.
    Returns {fbref_player_name: {feature: value}}.
    """
    import pandas as pd

    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"fbref_{season}.parquet"
    if use_cache and cache_file.exists():
        logger.info("Using cached FBref data: %s", cache_file)
        df = pd.read_parquet(cache_file)
        return {r["__player__"]: {k: r[k] for k in r.index if k != "__player__"}
                for _, r in df.iterrows()}

    try:
        import soccerdata as sd
    except ImportError:
        logger.error(
            "soccerdata not installed. Run:\n"
            "    pip install -r scripts/research/requirements-research.txt")
        sys.exit(1)

    # soccerdata wants "YYYY-YYYY" (e.g. 2024-25 -> 2024-2025)
    start = int(season[:4])
    sd_season = f"{start}-{start + 1}"
    logger.info("Scraping FBref PL %s (this hits FBref; cached afterwards)…", sd_season)
    fb = sd.FBref(leagues="ENG-Premier League", seasons=sd_season)

    per_player = {}        # normalized merge key -> {feature: value}
    minutes_by_player = {} # 90s for per-90 normalization
    display_name = {}      # merge key -> original FBref display name

    for stat_type in FBREF_STAT_TYPES:
        try:
            raw = fb.read_player_season_stats(stat_type=stat_type).reset_index()
        except Exception as e:
            logger.warning("FBref %s pull failed: %s", stat_type, e)
            continue

        player_col = _pick(raw, ["player"])
        nineties_col = _pick(raw, ["90s"])
        if player_col is None:
            continue

        for _, row in raw.iterrows():
            disp = str(row[player_col])
            key = _normalize(disp)
            display_name.setdefault(key, disp)
            if nineties_col is not None and key not in minutes_by_player:
                try:
                    minutes_by_player[key] = float(row[nineties_col])
                except (TypeError, ValueError):
                    pass
            bucket = per_player.setdefault(key, {})
            for out_name, st, cands, per90 in FBREF_FEATURES:
                if st != stat_type:
                    continue
                col = _pick(raw, cands)
                if col is None:
                    continue
                try:
                    bucket[out_name] = float(row[col])
                except (TypeError, ValueError):
                    pass

    # Normalize the per-90 features by the player's 90s
    for out_name, _st, _cands, per90 in FBREF_FEATURES:
        if not per90:
            continue
        for key, bucket in per_player.items():
            nineties = minutes_by_player.get(key, 0) or 0
            if out_name in bucket and nineties > 0:
                bucket[out_name] = bucket[out_name] / nineties
            elif out_name in bucket:
                bucket[out_name] = None  # no minutes → can't trust a per-90

    result = {display_name[k]: v for k, v in per_player.items()}

    # Cache
    records = []
    for name, feats in result.items():
        rec = {"__player__": name}
        rec.update(feats)
        records.append(rec)
    pd.DataFrame.from_records(records).to_parquet(cache_file, index=False)
    logger.info("Cached %d FBref player rows → %s", len(records), cache_file)
    return result


# ---------------------------------------------------------------------------
# Assembly + backtest
# ---------------------------------------------------------------------------
def load_understat_features(season: str, cache_dir: Path, use_cache: bool):
    """
    Pull Understat player-season stats (npxG, xA, xG chain/buildup, shots, key
    passes), normalized per-90. Cached to parquet. Returns
    {understat_player_name: {feature: value}}.
    """
    import pandas as pd

    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"understat_{season}.parquet"
    if use_cache and cache_file.exists():
        logger.info("Using cached Understat data: %s", cache_file)
        df = pd.read_parquet(cache_file)
        return {r["__player__"]: {k: r[k] for k in r.index if k != "__player__"}
                for _, r in df.iterrows()}

    try:
        import soccerdata as sd
    except ImportError:
        logger.error(
            "soccerdata not installed. Run:\n"
            "    pip install -r scripts/research/requirements-research.txt")
        sys.exit(1)

    start = int(season[:4])
    sd_season = f"{start}-{start + 1}"
    logger.info("Fetching Understat PL %s…", sd_season)
    us = sd.Understat(leagues="ENG-Premier League", seasons=sd_season)
    raw = us.read_player_season_stats().reset_index()

    result = {}
    for _, row in raw.iterrows():
        name = str(row["player"])
        nineties = (float(row["minutes"]) / 90.0) if row.get("minutes") else 0.0
        feats = {}
        for out_name, col, per90 in UNDERSTAT_FEATURES:
            if col is None:
                continue
            try:
                val = float(row[col])
            except (TypeError, ValueError, KeyError):
                continue
            feats[out_name] = (val / nineties) if (per90 and nineties > 0) else \
                              (None if per90 else val)
        # Derived: non-penalty xG per shot (finishing-quality proxy, not per-90)
        try:
            shots = float(row["shots"])
            feats["np_xg_per_shot"] = (float(row["np_xg"]) / shots) if shots > 0 else None
        except (TypeError, ValueError, KeyError):
            pass
        result[name] = feats

    records = []
    for name, feats in result.items():
        rec = {"__player__": name}
        rec.update(feats)
        records.append(rec)
    pd.DataFrame.from_records(records).to_parquet(cache_file, index=False)
    logger.info("Cached %d Understat player rows → %s", len(records), cache_file)
    return result


def assemble_frame(fpl_rows, fbref_by_name, name_map, feature_names):
    """Join FPL rows + FBref features into a single pandas DataFrame."""
    import pandas as pd

    records = []
    for r in fpl_rows:
        rec = dict(r)
        src_name = name_map.get(r["full_name"])
        feats = fbref_by_name.get(src_name, {}) if src_name else {}
        for fn in feature_names:
            rec[fn] = feats.get(fn)
        records.append(rec)

    df = pd.DataFrame.from_records(records)
    # Ordinal-encode the categorical baseline features
    df["price_tier_ord"] = df["price_tier"].map(
        {"budget": 0, "mid": 1, "premium": 2}).fillna(1)
    df["position_ord"] = df["position"].map(
        {"GKP": 0, "DEF": 1, "MID": 2, "FWD": 3}).fillna(-1)
    return df


def run_backtest(df, adv_feature_names, source="advanced"):
    """
    Like-for-like CV: a baseline model (cheap features only) vs an enriched model
    (baseline + advanced features), evaluated on identical GroupKFold-by-gameweek
    folds. Also reports the incumbent heuristic's raw MAE as the reference line.
    """
    import numpy as np
    try:
        from sklearn.ensemble import HistGradientBoostingRegressor
        from sklearn.model_selection import GroupKFold
        from sklearn.metrics import mean_absolute_error
        from sklearn.inspection import permutation_importance
    except ImportError:
        logger.error(
            "scikit-learn not installed. Run:\n"
            "    pip install -r scripts/research/requirements-research.txt")
        sys.exit(1)

    baseline_cols = ["predicted_points", "fixture_fdr", "price_tier_ord", "position_ord"]
    enriched_cols = baseline_cols + adv_feature_names
    label = source.capitalize()

    y = df["actual_points"].astype(float).values
    groups = df["gameweek"].values
    n_splits = min(5, df["gameweek"].nunique())
    if n_splits < 2:
        logger.error("Need ≥2 distinct gameweeks to cross-validate; found %d.",
                     df["gameweek"].nunique())
        sys.exit(1)
    gkf = GroupKFold(n_splits=n_splits)

    def cv_mae(cols):
        maes = []
        for tr, te in gkf.split(df, y, groups):
            model = HistGradientBoostingRegressor(
                max_iter=300, learning_rate=0.05, max_depth=3, random_state=42)
            model.fit(df.iloc[tr][cols], y[tr])
            maes.append(mean_absolute_error(y[te], model.predict(df.iloc[te][cols])))
        return float(np.mean(maes)), float(np.std(maes))

    incumbent_mae = float(np.mean(np.abs(df["predicted_points"].values - y)))
    base_mae, base_sd = cv_mae(baseline_cols)
    enr_mae, enr_sd = cv_mae(enriched_cols)

    logger.info("\n=== Backtest: MAE (lower is better) ===")
    logger.info("Rows: %d   GWs: %d   CV folds: %d",
                len(df), df["gameweek"].nunique(), n_splits)
    logger.info("Incumbent heuristic (predicted_points)   : %.3f", incumbent_mae)
    logger.info("Baseline model (cheap features)          : %.3f  ± %.3f", base_mae, base_sd)
    logger.info("Enriched model (+ %-8s features)      : %.3f  ± %.3f", label, enr_mae, enr_sd)
    delta = base_mae - enr_mae
    pct = 100 * delta / base_mae if base_mae else 0
    verdict = (f"{label} HELPS" if delta > enr_sd else
               "no meaningful lift" if abs(delta) <= enr_sd else
               f"{label} HURTS")
    logger.info("Δ vs baseline model: %+.3f MAE (%+.1f%%)  → %s", delta, pct, verdict)

    # Which advanced features carried weight? Permutation importance on one fold.
    tr, te = next(gkf.split(df, y, groups))
    model = HistGradientBoostingRegressor(
        max_iter=300, learning_rate=0.05, max_depth=3, random_state=42)
    model.fit(df.iloc[tr][enriched_cols], y[tr])
    imp = permutation_importance(
        model, df.iloc[te][enriched_cols], y[te],
        n_repeats=10, random_state=42, scoring="neg_mean_absolute_error")
    ranked = sorted(zip(enriched_cols, imp.importances_mean), key=lambda x: -x[1])
    logger.info("\n=== Feature importance (permutation, Δ MAE when shuffled) ===")
    for name, score in ranked:
        tag = f"  [{label}]" if name in adv_feature_names else ""
        logger.info("  %-18s %+.4f%s", name, score, tag)

    return {"incumbent_mae": incumbent_mae, "baseline_mae": base_mae,
            "enriched_mae": enr_mae, "delta": delta, "verdict": verdict}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    default_season = SEASONS[SEASONS.index(infer_season()) - 1]  # previous completed season
    parser.add_argument("--season", default=default_season,
                        help=f"FPL season, e.g. 2024-25 (default: {default_season})")
    parser.add_argument("--source", choices=["understat", "fbref"], default="understat",
                        help="Advanced-data source. understat (default, automated) "
                             "or fbref (broader metrics but often 403-blocked).")
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    parser.add_argument("--no-cache", action="store_true",
                        help="Re-fetch the source instead of using the cached parquet")
    args = parser.parse_args()

    if args.season not in SEASONS:
        logger.error("Unknown season %s. Known: %s", args.season, ", ".join(SEASONS))
        sys.exit(1)

    fpl_rows = load_fpl_dataset(args.season)
    if not fpl_rows:
        logger.error("No scored rows in prediction_accuracy for %s — nothing to test.",
                     args.season)
        sys.exit(1)

    if args.source == "understat":
        feats_by_name = load_understat_features(args.season, args.cache_dir,
                                                use_cache=not args.no_cache)
        feature_names = [f[0] for f in UNDERSTAT_FEATURES]
    else:
        feats_by_name = load_fbref_features(args.season, args.cache_dir,
                                            use_cache=not args.no_cache)
        feature_names = [f[0] for f in FBREF_FEATURES]

    if not feats_by_name:
        logger.error("No %s features returned (source may be blocked/empty).", args.source)
        sys.exit(1)

    name_map = match_players(fpl_rows, list(feats_by_name.keys()))
    df = assemble_frame(fpl_rows, feats_by_name, name_map, feature_names)
    run_backtest(df, feature_names, source=args.source)


if __name__ == "__main__":
    main()
