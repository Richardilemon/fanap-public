CREATE TABLE IF NOT EXISTS press_conference_signals (
    id SERIAL PRIMARY KEY,
    season VARCHAR(10) NOT NULL,
    gameweek INTEGER NOT NULL,
    player_name VARCHAR(100) NOT NULL,
    signal VARCHAR(20) NOT NULL,  -- 'available','doubt','injured','suspended','rotation_risk','returning'
    confidence NUMERIC(3,2) NOT NULL,
    raw_quote TEXT,
    source VARCHAR(30),           -- 'fpl_news', 'bbc_rss'
    created_at TIMESTAMP DEFAULT NOW(),
    UNIQUE (season, gameweek, player_name, signal)
);
CREATE INDEX IF NOT EXISTS idx_pcs_season_gw ON press_conference_signals(season, gameweek);
