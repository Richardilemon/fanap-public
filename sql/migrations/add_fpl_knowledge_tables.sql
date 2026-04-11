-- FPL knowledge base: persistent community wisdom entries harvested via SERP
CREATE TABLE IF NOT EXISTS fpl_knowledge (
    id          SERIAL PRIMARY KEY,
    category    TEXT NOT NULL CHECK (category IN ('team_breakdown', 'player_profile', 'chip_strategy', 'common_mistakes', 'general')),
    title       TEXT NOT NULL,
    content     TEXT NOT NULL,
    source_url  TEXT,
    source_query TEXT NOT NULL,
    fetched_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (source_query)
);

CREATE INDEX IF NOT EXISTS idx_fpl_knowledge_category ON fpl_knowledge (category);

-- Player reliability: season-level injury/absence records for top FPL assets
CREATE TABLE IF NOT EXISTS player_reliability (
    id                SERIAL PRIMARY KEY,
    player_name       TEXT NOT NULL,
    season            TEXT NOT NULL,
    injury_count      INTEGER NOT NULL DEFAULT 0,
    absence_gws       INTEGER NOT NULL DEFAULT 0,
    reliability_score FLOAT NOT NULL CHECK (reliability_score >= 0 AND reliability_score <= 1),
    notes             TEXT,
    fetched_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (player_name, season)
);

CREATE INDEX IF NOT EXISTS idx_player_reliability_season ON player_reliability (season);
