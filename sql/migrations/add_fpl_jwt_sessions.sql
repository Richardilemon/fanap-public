-- Migration: server-side FPL JWT sessions (F-7 security fix)
-- Run once against the production database.
-- Stores FPL JWT tokens server-side so they never appear in the client cookie.

CREATE TABLE IF NOT EXISTS fpl_jwt_sessions (
    ref         UUID PRIMARY KEY,
    jwt_token   TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at  TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS fpl_jwt_sessions_expires_at_idx ON fpl_jwt_sessions (expires_at);

-- Belt-and-suspenders index for the unique-active-subscription constraint (F-8/F-9).
-- Prevents two concurrent INSERTs from creating duplicate active subscriptions
-- for the same user even if the application-level cancel+insert races.
CREATE UNIQUE INDEX IF NOT EXISTS subscriptions_one_active_per_user
    ON subscriptions (user_id)
    WHERE status = 'active';

-- Belt-and-suspenders for early-adopter slot uniqueness (F-8).
-- The application already serialises with SELECT FOR UPDATE, but this index
-- makes the DB the final arbiter so a duplicate slot is always rejected.
CREATE UNIQUE INDEX IF NOT EXISTS subscriptions_early_adopter_slot_unique
    ON subscriptions (early_adopter_slot)
    WHERE is_early_adopter = TRUE;
