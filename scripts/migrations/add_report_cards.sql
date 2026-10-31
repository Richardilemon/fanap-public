-- Decision report card (spec docs/superpowers/specs/2026-10-29-decision-report-card-design.md §4.1)

-- Deadline chance of playing; NULL = FPL reported no flag (treated as 100).
ALTER TABLE prediction_snapshots
    ADD COLUMN IF NOT EXISTS chance_of_playing SMALLINT NULL;

-- Cache of graded final gameweeks. Season is in the key: FPL reuses player_id.
CREATE TABLE IF NOT EXISTS report_cards (
    season           TEXT    NOT NULL,
    team_id          INTEGER NOT NULL,
    gameweek         INTEGER NOT NULL,
    grading_version  INTEGER NOT NULL,
    team_name        TEXT    NOT NULL,
    payload          JSONB   NOT NULL,
    reconstructed    BOOLEAN NOT NULL,
    computed_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (season, team_id, gameweek, grading_version)
);
