-- Subscription & Payment Schema for Fanap Freemium Model
-- Run against Neon DB to create tables

-- =========================================================================
-- SUBSCRIPTIONS TABLE
-- =========================================================================
CREATE TABLE IF NOT EXISTS subscriptions (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    plan VARCHAR(30) NOT NULL DEFAULT 'free'
        CHECK (plan IN ('free', 'gw_pass', 'premium_early', 'premium_regular')),
    status VARCHAR(20) NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'expired', 'cancelled', 'past_due')),
    billing_cycle VARCHAR(10) DEFAULT 'monthly'
        CHECK (billing_cycle IN ('monthly', 'yearly', 'once')),
    price_cents INTEGER NOT NULL DEFAULT 0,
    currency VARCHAR(5) NOT NULL DEFAULT 'USD',

    started_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    expires_at TIMESTAMP WITH TIME ZONE,
    cancelled_at TIMESTAMP WITH TIME ZONE,

    -- GW-anchored pass window (gw_pass only; NULL elsewhere).
    -- access_starts_at NULL = access from purchase.
    gw_pass_gameweek INTEGER,
    access_starts_at TIMESTAMP WITH TIME ZONE,

    payment_provider VARCHAR(30),
    -- Note: column name is legacy; now stores the Polar subscription ID for
    -- card payments. Was previously used for Paystack, then LemonSqueezy.
    paystack_subscription_code VARCHAR(100),
    paystack_customer_code VARCHAR(100),

    is_early_adopter BOOLEAN DEFAULT FALSE,
    early_adopter_slot INTEGER,

    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_subscriptions_user_id ON subscriptions(user_id);
CREATE INDEX IF NOT EXISTS idx_subscriptions_status ON subscriptions(status);
CREATE INDEX IF NOT EXISTS idx_subscriptions_early_adopter ON subscriptions(is_early_adopter) WHERE is_early_adopter = TRUE;

-- =========================================================================
-- PAYMENTS TABLE
-- =========================================================================
CREATE TABLE IF NOT EXISTS payments (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    subscription_id INTEGER REFERENCES subscriptions(id) ON DELETE SET NULL,
    amount_cents INTEGER NOT NULL,
    currency VARCHAR(5) NOT NULL DEFAULT 'USD',
    status VARCHAR(20) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'success', 'failed', 'refunded')),

    provider VARCHAR(30) NOT NULL
        CHECK (provider IN ('polar', 'crypto_nowpayments')),
    provider_reference VARCHAR(200),
    provider_data JSONB,

    crypto_currency VARCHAR(20),
    crypto_amount VARCHAR(50),
    crypto_address VARCHAR(200),

    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_payments_user_id ON payments(user_id);
CREATE INDEX IF NOT EXISTS idx_payments_subscription_id ON payments(subscription_id);
CREATE INDEX IF NOT EXISTS idx_payments_provider_reference ON payments(provider_reference);

-- =========================================================================
-- SCOUT USAGE TABLE (rate limiting)
-- =========================================================================
CREATE TABLE IF NOT EXISTS scout_usage (
    id SERIAL PRIMARY KEY,
    session_id VARCHAR(100) NOT NULL,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    usage_date DATE NOT NULL DEFAULT CURRENT_DATE,
    used_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_scout_usage_session_date ON scout_usage(session_id, usage_date);
CREATE INDEX IF NOT EXISTS idx_scout_usage_user_date ON scout_usage(user_id, usage_date);
