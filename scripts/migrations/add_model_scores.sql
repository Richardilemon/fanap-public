-- Champion/challenger scoring (docs/model_decisions.md D3).
-- One row per (player, method) for each final GW, scored against FPL's
-- event/{gw}/live points by player id. Season is in the key: FPL reuses player_id.
CREATE TABLE IF NOT EXISTS model_scores (
    season             TEXT    NOT NULL,
    gameweek           INTEGER NOT NULL,
    player_id          INTEGER NOT NULL,
    prediction_method  TEXT    NOT NULL,
    benchmark          NUMERIC(6,2) NOT NULL,  -- prediction as compared (chance applied for fanap's models)
    actual_points      INTEGER NOT NULL,
    minutes            INTEGER NOT NULL,
    scored_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (season, gameweek, player_id, prediction_method)
);
