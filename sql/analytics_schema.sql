-- Analytics: page_views table for tracking user growth
CREATE TABLE IF NOT EXISTS page_views (
    id SERIAL PRIMARY KEY,
    session_id VARCHAR(100) NOT NULL,
    user_id INTEGER,
    path VARCHAR(500) NOT NULL,
    referrer TEXT,
    ip_hash VARCHAR(64),
    country_code VARCHAR(2),
    user_agent TEXT,
    is_authenticated BOOLEAN DEFAULT FALSE,
    response_time_ms INTEGER,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- Indexes for dashboard queries
CREATE INDEX IF NOT EXISTS idx_pv_created ON page_views(created_at);
CREATE INDEX IF NOT EXISTS idx_pv_session ON page_views(session_id, created_at);
CREATE INDEX IF NOT EXISTS idx_pv_path ON page_views(path, created_at);
