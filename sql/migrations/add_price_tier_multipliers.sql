-- Price tier multipliers for prediction recalibration.
-- Allows the feedback loop to independently adjust predictions for
-- budget (<£6m), mid (£6–9m), and premium (>£9m) players.
-- Initial premium default is 0.92 to correct observed +1.10 bias immediately.

CREATE TABLE IF NOT EXISTS price_tier_multipliers (
    id              SERIAL PRIMARY KEY,
    season          VARCHAR(10) NOT NULL,
    price_tier      VARCHAR(20) NOT NULL,          -- 'budget', 'mid', 'premium'
    multiplier      NUMERIC(5, 3) NOT NULL,
    previous_multiplier NUMERIC(5, 3),
    bias_at_adjustment  NUMERIC(6, 3),
    sample_size     INTEGER,
    adjusted_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (season, price_tier)
);
