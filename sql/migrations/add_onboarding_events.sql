-- Migration: add onboarding_events table for funnel analytics
-- Run once against the production database.

CREATE TABLE IF NOT EXISTS onboarding_events (
    id          SERIAL PRIMARY KEY,
    user_id     INTEGER REFERENCES users(id) ON DELETE CASCADE,
    event_type  VARCHAR(50) NOT NULL,
    step        INTEGER,
    created_at  TIMESTAMP DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_onboarding_events_user
    ON onboarding_events (user_id, event_type);
