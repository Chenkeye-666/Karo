-- V0.2 ACC-02：SQLite 不支持 ALTER COLUMN，前置钩子已安全重建 user_account 令 phone 可空，本句幂等确保索引存在
CREATE INDEX IF NOT EXISTS idx_oauth_user ON user_oauth (user_id);
