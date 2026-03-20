CREATE INDEX IF NOT EXISTS idx_pgs_player_season_gw
    ON player_gameweek_stats (player_id, season, gameweek);
CREATE INDEX IF NOT EXISTS idx_pgs_season_gw
    ON player_gameweek_stats (season, gameweek);
CREATE INDEX IF NOT EXISTS idx_ownership_gw_season
    ON ownership_snapshots (gameweek, season);
CREATE INDEX IF NOT EXISTS idx_dna_transfers_user_season
    ON manager_dna_transfers (user_id, season);
CREATE INDEX IF NOT EXISTS idx_prediction_snapshots_gw_season
    ON prediction_snapshots (gameweek, season);
