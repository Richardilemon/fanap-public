-- Pre-GW snapshots (Fanap's pre-deadline captain options, transfer trends,
-- mispricing picks) move from local data/gw{N}_pregw.json files into the DB,
-- so the scheduled GitHub Actions jobs and the web app share one durable copy.
-- The post-GW recap / public captain scorecard grades these against results.
--
-- Keyed by (season, gameweek): the old files had no season, so GW26 of one
-- season would overwrite GW26 of the last.
--
-- intel/gw_tracking.py refuses to store a snapshot at/after its deadline.
--
-- Idempotent: safe to re-run.

CREATE TABLE IF NOT EXISTS gw_pregw_snapshot (
    season      VARCHAR(10) NOT NULL,
    gameweek    INT         NOT NULL,
    captured_at TIMESTAMPTZ NOT NULL,
    deadline    TIMESTAMPTZ NOT NULL,
    data        JSONB       NOT NULL,
    PRIMARY KEY (season, gameweek),
    CHECK (captured_at < deadline)
);
