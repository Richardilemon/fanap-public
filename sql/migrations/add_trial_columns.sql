-- Migration: add free trial columns to subscriptions table
-- Run once against the production database.

ALTER TABLE subscriptions
    ADD COLUMN IF NOT EXISTS trial_started_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS trial_expires_at  TIMESTAMPTZ;
