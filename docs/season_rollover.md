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
   `teams`, and `events` for the upcoming season). Player IDs are recycled, so
   season is part of every DB key — do not mix seasons.
2. **Pin the read side to the old season** while loading, if the calendar has
   already flipped to August: set `FPL_SEASON=2025-26` in the Render env.
3. **Run ingestion** for the new season (these use `infer_season()` and will
   write `2026-27` once it's August):
   - `python scripts/load_teams_live.py`
   - `python scripts/sync_players.py`
   - the gameweek/fixture loaders invoked by `weekly_update_auto.py`
4. **Verify** the DB has new-season rows:
   ```sql
   SELECT DISTINCT season FROM teams;
   SELECT DISTINCT season FROM players;
   SELECT season, COUNT(*) FROM game_weeks GROUP BY season;
   ```
5. **Flip the read side:** set `FPL_SEASON=2026-27` in the Render env and
   redeploy. (Or, if the DB was ready before August, just unset `FPL_SEASON` and
   let `infer_season()` handle it.)
6. **Confirm** pages now query the new season; the My Team offseason banner
   clears automatically once FPL flags the first gameweek as `is_next`/current.

## Notes

- `routes/world_cup.py` `_STATS_SEASON` is intentionally pinned (`# season-pinned`)
  to the completed season's curated snapshot and is **not** driven by
  `get_current_season()`. Leave it until you deliberately refresh that page.
- The guard test `tests/test_season_scoping.py` ensures no query joins a
  season-scoped table without constraining `season`. `tests/test_season.py`
  covers the resolver/offseason logic and guards against new hardcoded season
  literals in `routes/` and `services/`.
