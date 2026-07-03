-- F-9 (belt-and-braces): reject duplicate active subscriptions at the DB
-- level so the webhook/polling activation race can never double-activate.
-- Application-level idempotency (provider_reference lookup) already covers
-- the normal path; this is the last line of defence.
--
-- Before applying, check for existing violations:
--   SELECT user_id, COUNT(*) FROM subscriptions
--   WHERE status = 'active' GROUP BY user_id HAVING COUNT(*) > 1;
-- Resolve any duplicates (keep the newest, mark others 'cancelled'),
-- then apply:

CREATE UNIQUE INDEX IF NOT EXISTS uniq_active_subscription_per_user
    ON subscriptions (user_id)
    WHERE status = 'active';
