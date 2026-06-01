-- Marketing Phase 1 — referrer-alert table
--
-- Tracks every external referrer domain we've ever seen so the daily alert
-- script can surface NEW domains as marketing intel (creator mentions,
-- aggregator embeds, niche communities). visit_count + last_seen support
-- ranking and "long-tail" reports.

CREATE TABLE IF NOT EXISTS known_referrers (
    domain       TEXT PRIMARY KEY,
    first_seen   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_seen    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    visit_count  BIGINT NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_known_referrers_last_seen
    ON known_referrers (last_seen DESC);
