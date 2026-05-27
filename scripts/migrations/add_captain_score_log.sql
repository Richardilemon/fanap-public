-- Wave 1b — captain_score service shadow-mode logging
--
-- Every CaptainScoreService.score() call inserts one row. After 2-3 GWs of
-- live data, we run a CORR comparison between empirical_mean and
-- adjusted_mean against actual total_points to decide whether to flip
-- shadow_mode off in the API response.

CREATE TABLE IF NOT EXISTS captain_score_log (
    id              BIGSERIAL PRIMARY KEY,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    season          TEXT NOT NULL,
    gameweek        INTEGER NOT NULL,
    player_id       INTEGER NOT NULL,
    empirical_mean  NUMERIC(6, 3),
    adjusted_mean   NUMERIC(6, 3),
    risk_flags      TEXT[],
    signals_used    JSONB
);

CREATE INDEX IF NOT EXISTS idx_captain_score_log_season_gw
    ON captain_score_log (season, gameweek);

CREATE INDEX IF NOT EXISTS idx_captain_score_log_player
    ON captain_score_log (player_id, season, gameweek);
