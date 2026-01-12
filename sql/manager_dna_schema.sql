-- Manager DNA + Herd Pressure Schema
-- Run this to create the tables needed for behavioral tracking

-- =============================================================================
-- 1. USERS TABLE - Persistent user identity
-- =============================================================================
CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    email VARCHAR(255) UNIQUE NOT NULL,
    fpl_team_id INTEGER,
    created_at TIMESTAMP DEFAULT NOW(),
    last_login TIMESTAMP,
    settings JSONB DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
CREATE INDEX IF NOT EXISTS idx_users_fpl_team_id ON users(fpl_team_id);

-- =============================================================================
-- 2. MANAGER DECISIONS - Per-gameweek snapshot of user choices
-- =============================================================================
CREATE TABLE IF NOT EXISTS manager_decisions (
    id SERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    season TEXT NOT NULL,
    gameweek INTEGER NOT NULL,
    recorded_at TIMESTAMP DEFAULT NOW(),

    -- Captain choice
    captain_player_id INTEGER,
    captain_name VARCHAR(100),
    captain_ownership DECIMAL(5,2),
    captain_eo DECIMAL(5,2),
    captain_points INTEGER,
    captain_was_popular BOOLEAN,

    -- Transfer timing
    transfer_day_of_week INTEGER,
    transfer_hours_before_deadline INTEGER,
    transfers_count INTEGER DEFAULT 0,
    points_hit INTEGER DEFAULT 0,

    -- Transfer details
    transfers_in JSONB DEFAULT '[]'::jsonb,
    transfers_out JSONB DEFAULT '[]'::jsonb,
    chased_form BOOLEAN DEFAULT false,
    targeted_fixtures BOOLEAN DEFAULT false,

    -- Chip usage
    chip_used VARCHAR(20),

    -- Team composition at decision time
    team_template_score DECIMAL(3,2),
    differentials_count INTEGER DEFAULT 0,

    -- Outcomes (filled after GW ends)
    gw_rank INTEGER,
    gw_points INTEGER,
    overall_rank INTEGER,
    rank_change INTEGER,

    UNIQUE(user_id, season, gameweek)
);

CREATE INDEX IF NOT EXISTS idx_decisions_user_season ON manager_decisions(user_id, season);
CREATE INDEX IF NOT EXISTS idx_decisions_gameweek ON manager_decisions(season, gameweek);

-- =============================================================================
-- 3. MANAGER PROFILES - Aggregated behavioral metrics
-- =============================================================================
CREATE TABLE IF NOT EXISTS manager_profiles (
    id SERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    season TEXT NOT NULL,
    updated_at TIMESTAMP DEFAULT NOW(),

    -- Captain tendencies
    captain_template_rate DECIMAL(3,2) DEFAULT 0,
    captain_avg_ownership DECIMAL(5,2) DEFAULT 0,
    captain_success_rate DECIMAL(3,2) DEFAULT 0,

    -- Transfer tendencies
    avg_transfer_timing DECIMAL(4,1) DEFAULT 0,
    early_transfer_rate DECIMAL(3,2) DEFAULT 0,
    form_chaser_rate DECIMAL(3,2) DEFAULT 0,
    fixture_targeter_rate DECIMAL(3,2) DEFAULT 0,
    hit_taker_rate DECIMAL(3,2) DEFAULT 0,
    avg_hits_per_season DECIMAL(3,1) DEFAULT 0,

    -- Risk profile
    differentials_affinity DECIMAL(3,2) DEFAULT 0,
    template_deviation DECIMAL(3,2) DEFAULT 0,

    -- Reaction patterns
    panic_transfer_rate DECIMAL(3,2) DEFAULT 0,
    green_arrow_hold_rate DECIMAL(3,2) DEFAULT 0,

    -- Chip strategy
    chip_timing_pattern VARCHAR(100),

    -- Classification
    manager_archetype VARCHAR(50) DEFAULT 'unknown',
    confidence_score DECIMAL(3,2) DEFAULT 0,

    UNIQUE(user_id, season)
);

CREATE INDEX IF NOT EXISTS idx_profiles_user ON manager_profiles(user_id);

-- =============================================================================
-- 4. OWNERSHIP SNAPSHOTS - Daily ownership tracking
-- =============================================================================
CREATE TABLE IF NOT EXISTS ownership_snapshots (
    id SERIAL PRIMARY KEY,
    season TEXT NOT NULL,
    gameweek INTEGER NOT NULL,
    snapshot_at TIMESTAMP DEFAULT NOW(),

    player_id INTEGER NOT NULL,
    player_name VARCHAR(100),
    team_name VARCHAR(50),
    position VARCHAR(10),

    -- Ownership metrics
    overall_ownership DECIMAL(5,2),

    -- Transfer velocity
    net_transfers INTEGER DEFAULT 0,
    transfers_in INTEGER DEFAULT 0,
    transfers_out INTEGER DEFAULT 0,

    -- Captain metrics (from live data when available)
    captain_percentage DECIMAL(5,2) DEFAULT 0,
    effective_ownership DECIMAL(5,2) DEFAULT 0,

    -- Derived flags
    is_template BOOLEAN DEFAULT false,
    is_rising BOOLEAN DEFAULT false,
    is_falling BOOLEAN DEFAULT false,

    -- One snapshot per player per gameweek per day
    snapshot_date DATE DEFAULT CURRENT_DATE,

    UNIQUE(season, gameweek, player_id, snapshot_date)
);

CREATE INDEX IF NOT EXISTS idx_ownership_season_gw ON ownership_snapshots(season, gameweek);
CREATE INDEX IF NOT EXISTS idx_ownership_player ON ownership_snapshots(player_id);
CREATE INDEX IF NOT EXISTS idx_ownership_template ON ownership_snapshots(season, gameweek, is_template);
CREATE INDEX IF NOT EXISTS idx_ownership_snapshot_date ON ownership_snapshots(snapshot_at);

-- =============================================================================
-- 5. HERD METRICS - Weekly aggregated crowd behavior
-- =============================================================================
CREATE TABLE IF NOT EXISTS herd_metrics (
    id SERIAL PRIMARY KEY,
    season TEXT NOT NULL,
    gameweek INTEGER NOT NULL,
    calculated_at TIMESTAMP DEFAULT NOW(),

    -- Top captain choices
    top_captain_id INTEGER,
    top_captain_name VARCHAR(100),
    top_captain_pct DECIMAL(5,2),

    second_captain_id INTEGER,
    second_captain_name VARCHAR(100),
    second_captain_pct DECIMAL(5,2),

    third_captain_id INTEGER,
    third_captain_name VARCHAR(100),
    third_captain_pct DECIMAL(5,2),

    -- Template definition (top 15 by ownership)
    template_players JSONB DEFAULT '[]'::jsonb,

    -- Movement leaders
    biggest_risers JSONB DEFAULT '[]'::jsonb,
    biggest_fallers JSONB DEFAULT '[]'::jsonb,

    -- Contrarian opportunities
    contrarian_picks JSONB DEFAULT '[]'::jsonb,

    UNIQUE(season, gameweek)
);

CREATE INDEX IF NOT EXISTS idx_herd_season_gw ON herd_metrics(season, gameweek);

-- =============================================================================
-- HELPER FUNCTIONS
-- =============================================================================

-- Function to classify manager archetype based on profile metrics
CREATE OR REPLACE FUNCTION classify_manager_archetype(
    p_captain_template_rate DECIMAL,
    p_differentials_affinity DECIMAL,
    p_form_chaser_rate DECIMAL,
    p_fixture_targeter_rate DECIMAL,
    p_panic_transfer_rate DECIMAL,
    p_hit_taker_rate DECIMAL
) RETURNS VARCHAR(50) AS $$
BEGIN
    -- High template following + low differentials = template_follower
    IF p_captain_template_rate > 0.7 AND p_differentials_affinity < 0.2 THEN
        RETURN 'template_follower';
    END IF;

    -- Low template + high differentials = contrarian
    IF p_captain_template_rate < 0.3 AND p_differentials_affinity > 0.4 THEN
        RETURN 'contrarian';
    END IF;

    -- High form chasing = form_chaser
    IF p_form_chaser_rate > 0.6 THEN
        RETURN 'form_chaser';
    END IF;

    -- High fixture targeting = fixture_trader
    IF p_fixture_targeter_rate > 0.6 THEN
        RETURN 'fixture_trader';
    END IF;

    -- High panic rate = reactive_manager
    IF p_panic_transfer_rate > 0.5 THEN
        RETURN 'reactive_manager';
    END IF;

    -- High hit rate = aggressive_trader
    IF p_hit_taker_rate > 0.4 THEN
        RETURN 'aggressive_trader';
    END IF;

    -- Default
    RETURN 'balanced';
END;
$$ LANGUAGE plpgsql;
