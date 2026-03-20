CREATE TABLE IF NOT EXISTS computed_insights (
    user_id       INTEGER NOT NULL,
    gameweek      INTEGER NOT NULL,
    insight_type  TEXT NOT NULL,
    json_data     JSONB NOT NULL,
    computed_at   TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (user_id, gameweek, insight_type)
);
CREATE INDEX IF NOT EXISTS idx_computed_insights_user_gw
    ON computed_insights (user_id, gameweek);
