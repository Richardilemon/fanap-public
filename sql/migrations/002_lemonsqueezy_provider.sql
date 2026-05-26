-- Migrate payments provider constraint from Paystack to LemonSqueezy.
-- Run once against production DB before deploying the LemonSqueezy integration.
ALTER TABLE payments DROP CONSTRAINT IF EXISTS payments_provider_check;
ALTER TABLE payments ADD CONSTRAINT payments_provider_check
    CHECK (provider IN ('lemonsqueezy', 'crypto_nowpayments'));
