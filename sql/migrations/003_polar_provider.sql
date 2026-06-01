-- Migrate payments provider constraint from LemonSqueezy to Polar.sh.
-- Run once against production DB before deploying the Polar integration.
-- (Note: the LS integration was never approved, so no rows with provider='lemonsqueezy' exist.)
ALTER TABLE payments DROP CONSTRAINT IF EXISTS payments_provider_check;
ALTER TABLE payments ADD CONSTRAINT payments_provider_check
    CHECK (provider IN ('polar', 'crypto_nowpayments'));
