-- Make gw_recap season-aware so recaps span seasons without GW collisions.
--
-- Before: PRIMARY KEY (gameweek) — GW1 of 2026-27 would overwrite GW1 of 2025-26.
-- After:  PRIMARY KEY (season, gameweek). Existing rows backfilled to 2025-26.
--
-- Idempotent: safe to re-run.

ALTER TABLE gw_recap ADD COLUMN IF NOT EXISTS season VARCHAR(10);

-- Backfill existing single-season data.
UPDATE gw_recap SET season = '2025-26' WHERE season IS NULL;

ALTER TABLE gw_recap ALTER COLUMN season SET NOT NULL;

-- Swap the primary key from (gameweek) to (season, gameweek).
ALTER TABLE gw_recap DROP CONSTRAINT IF EXISTS gw_recap_pkey;
ALTER TABLE gw_recap ADD CONSTRAINT gw_recap_pkey PRIMARY KEY (season, gameweek);
