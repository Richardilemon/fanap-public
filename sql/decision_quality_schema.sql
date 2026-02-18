-- Decision Quality Schema
-- Run this to create the transfer_decision_quality table and augment manager_profiles

CREATE TABLE IF NOT EXISTS transfer_decision_quality (
    id SERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    season TEXT NOT NULL,
    gameweek INTEGER NOT NULL,
    player_in_id INTEGER NOT NULL,
    player_in_name VARCHAR(100) NOT NULL,
    player_out_id INTEGER NOT NULL,
    player_out_name VARCHAR(100) NOT NULL,
    decision_score INTEGER NOT NULL,
    fixture_score INTEGER,
    form_score INTEGER,
    timing_score INTEGER,
    fit_score INTEGER,
    positioning_score INTEGER,
    decision_label VARCHAR(30),
    player_in_points_scored INTEGER,
    player_out_points_scored INTEGER,
    outcome_label VARCHAR(20),
    created_at TIMESTAMP DEFAULT NOW(),
    UNIQUE(user_id, season, gameweek, player_in_id, player_out_id)
);

CREATE INDEX IF NOT EXISTS idx_tdq_user_season ON transfer_decision_quality(user_id, season);

-- Add patience + DQA columns to manager_profiles
ALTER TABLE manager_profiles ADD COLUMN IF NOT EXISTS avg_hold_duration DECIMAL(4,1);
ALTER TABLE manager_profiles ADD COLUMN IF NOT EXISTS patience_class VARCHAR(20);
ALTER TABLE manager_profiles ADD COLUMN IF NOT EXISTS quick_sells_pct DECIMAL(5,2);
ALTER TABLE manager_profiles ADD COLUMN IF NOT EXISTS decision_quality_avg DECIMAL(5,2);
