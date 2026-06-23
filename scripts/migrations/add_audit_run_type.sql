-- Allow 'audit' as a tweet_drafts.run_type (the recurring public Track Record
-- thread). Before: CHECK (run_type IN ('pre','post')).
--
-- Idempotent: safe to re-run.

ALTER TABLE tweet_drafts DROP CONSTRAINT IF EXISTS tweet_drafts_run_type_check;

ALTER TABLE tweet_drafts ADD CONSTRAINT tweet_drafts_run_type_check
    CHECK (run_type IN ('pre', 'post', 'audit'));
