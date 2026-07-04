-- GW-anchored pass: bind each gw_pass subscription to a gameweek and give it
-- an explicit access window. access_starts_at NULL = access from purchase
-- (legacy rows and non-pass plans are unaffected).

ALTER TABLE subscriptions
    ADD COLUMN IF NOT EXISTS gw_pass_gameweek INTEGER,
    ADD COLUMN IF NOT EXISTS access_starts_at TIMESTAMP WITH TIME ZONE;
