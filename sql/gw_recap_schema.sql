CREATE TABLE IF NOT EXISTS gw_recap (
    gameweek          INTEGER PRIMARY KEY,
    generated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    captain_results   JSONB NOT NULL DEFAULT '[]',
    kneejerk_sells    JSONB NOT NULL DEFAULT '[]',
    mispricing_results JSONB NOT NULL DEFAULT '[]',
    tweet_summaries   JSONB NOT NULL DEFAULT '[]'
);
