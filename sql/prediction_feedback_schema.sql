-- Prediction Feedback Loop Schema
-- Stores pre-GW prediction snapshots and post-GW accuracy scores

-- Per-player predictions captured before each gameweek deadline
CREATE TABLE IF NOT EXISTS prediction_snapshots (
    id SERIAL PRIMARY KEY,
    season VARCHAR(10) NOT NULL,
    gameweek INTEGER NOT NULL,
    player_id INTEGER NOT NULL,
    player_name VARCHAR(100),
    position VARCHAR(5),
    predicted_points NUMERIC(6,2) NOT NULL,
    form_value NUMERIC(5,2),
    price NUMERIC(5,1),
    next_fixture_fdr INTEGER,
    fdr_multiplier NUMERIC(4,2),
    is_dgw BOOLEAN DEFAULT FALSE,
    prediction_method VARCHAR(30) DEFAULT 'ppg_x_fdr',
    chance_of_playing SMALLINT,
    created_at TIMESTAMP DEFAULT NOW(),
    UNIQUE (season, gameweek, player_id, prediction_method)
);

-- Scored predictions: snapshot joined with actual results
CREATE TABLE IF NOT EXISTS prediction_accuracy (
    id SERIAL PRIMARY KEY,
    season VARCHAR(10) NOT NULL,
    gameweek INTEGER NOT NULL,
    player_id INTEGER NOT NULL,
    predicted_points NUMERIC(6,2) NOT NULL,
    actual_points INTEGER NOT NULL,
    absolute_error NUMERIC(6,2) NOT NULL,
    signed_error NUMERIC(6,2) NOT NULL,
    position VARCHAR(5),
    fixture_fdr INTEGER,
    price_tier VARCHAR(10),
    scored_at TIMESTAMP DEFAULT NOW(),
    UNIQUE (season, gameweek, player_id)
);

-- Indexes for dashboard queries
CREATE INDEX IF NOT EXISTS idx_pred_snap_season_gw ON prediction_snapshots(season, gameweek);
CREATE INDEX IF NOT EXISTS idx_pred_acc_season_gw ON prediction_accuracy(season, gameweek);
CREATE INDEX IF NOT EXISTS idx_pred_acc_position ON prediction_accuracy(position);
CREATE INDEX IF NOT EXISTS idx_pred_acc_fdr ON prediction_accuracy(fixture_fdr);

-- Dynamic FDR multipliers adjusted by the prediction feedback loop
CREATE TABLE IF NOT EXISTS fdr_multipliers (
    id SERIAL PRIMARY KEY,
    season VARCHAR(10) NOT NULL,
    fdr_bracket VARCHAR(20) NOT NULL,  -- 'easy', 'medium', 'hard'
    multiplier NUMERIC(4,2) NOT NULL,
    previous_multiplier NUMERIC(4,2),
    bias_at_adjustment NUMERIC(6,2),
    sample_size INTEGER,
    adjusted_at TIMESTAMP DEFAULT NOW(),
    UNIQUE (season, fdr_bracket)
);

-- Decision report card: cache of graded final gameweeks.
-- Season is in the key: FPL reuses player_id.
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
