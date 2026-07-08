# FPL Season Rollover Runbook

When FPL ends a season (final GW finished) and later wipes `bootstrap-static`
to the next season, Fanap needs a controlled cutover. This is the order of
operations for moving from e.g. `2025-26` to `2026-27`.

## How the season is resolved

- **Read side** (every page/query) uses `services.season.get_current_season()`.
  It returns the `FPL_SEASON` env var if set, otherwise the calendar-based
  `scripts.utils.infer_season.infer_season()` (which flips to the new season on
  1 August).
- **Ingestion side** (`weekly_update_auto.py`, `scripts/load_teams_live.py`,
  `scripts/sync_players.py`, …) already calls `infer_season()` directly, so it
  begins writing the new season automatically once the calendar flips.

`FPL_SEASON` exists so you can pin the read side to the old season while the new
season's data is still loading (calendar may flip before the DB is populated),
then flip it deliberately.

## The offseason gap

Between the final GW finishing and FPL opening team selection for the new
season, there is no live gameweek. `services.season.is_offseason(bootstrap)`
detects this. The My Team views use it so that, when FPL has no picks yet, the
user sees a friendly "season hasn't started" state instead of being told their
Team ID is invalid and disconnected.

## Cutover steps

1. **Wait for FPL to publish the new `bootstrap-static`** (new `elements`,
   `teams`, and `events` for the upcoming season). The daily
   rollover watcher (scripts/rollover_watch.py, part of the daily ops cron) sends a Telegram
   alert the day this happens, and re-alerts daily until step 3 loads data.
   Player IDs are recycled, so season is part of every DB key — do not mix
   seasons.
2. **Pin the read side to the old season** while loading, if the calendar has
   already flipped to August: set `FPL_SEASON=2025-26` in the Render env.
3. **Run ingestion** for the new season (these use `infer_season()` and will
   write `2026-27` once it's August):
   - `python scripts/load_teams_live.py`
   - `python scripts/sync_players.py`
   - the gameweek/fixture loaders invoked by `weekly_update_auto.py`
4. **Verify** the DB has new-season rows. Run the preflight check — it reads the
   season-scoped tables and the live bootstrap and gives a READY / NOT READY
   verdict (read-only, safe to run anytime):
   ```bash
   python scripts/rollover_preflight.py 2026-27
   ```
   It exits 0 only when `game_weeks`, `teams`, `fixtures`, and
   `player_gameweek_stats` all have rows for the target season. (Equivalent
   manual check: `SELECT season, COUNT(*) FROM game_weeks GROUP BY season;` etc.)
5. **Flip the read side:** set `FPL_SEASON=2026-27` in the Render env and
   redeploy. (Or, if the DB was ready before August, just unset `FPL_SEASON` and
   let `infer_season()` handle it.)
6. **Confirm** pages now query the new season; the My Team offseason banner
   clears automatically once FPL flags the first gameweek as `is_next`/current.

## Off-season cron behaviour (verified)

- The scheduled jobs (`sync_players` and the daily ops cron on Render;
  `scrape_press_conferences`, `snapshot_predictions`, `score_predictions` on
  GitHub Actions) no-op gracefully in the off-season and auto-resume at GW1 —
  no action needed.
- `weekly_update_auto.py` detects the off-season via `is_offseason(bootstrap)`:
  it loads the season masters (teams, players, fixtures) and skips live per-GW
  work (player stats, herd, scoring), exiting 0 instead of crashing. So running
  it during the gap is safe and helps pre-load the new season.
- Changing `FPL_SEASON` in the Render dashboard **triggers a redeploy**, which
  re-imports the services that capture the season at import time — so the env
  flip is picked up without any separate restart step.

## Notes

- `routes/world_cup.py` `_STATS_SEASON` is intentionally pinned (`# season-pinned`)
  to the completed season's curated snapshot and is **not** driven by
  `get_current_season()`. Leave it until you deliberately refresh that page.
- The guard test `tests/test_season_scoping.py` ensures no query joins a
  season-scoped table without constraining `season`. `tests/test_season.py`
  covers the resolver/offseason logic and guards against new hardcoded season
  literals in `routes/` and `services/`.
