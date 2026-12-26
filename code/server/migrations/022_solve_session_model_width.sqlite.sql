-- SQLite 不支持 MODIFY COLUMN，前置钩子已安全重建 solve_session 令 model 放宽到 VARCHAR(64)，本句幂等确保索引存在
CREATE INDEX IF NOT EXISTS idx_solve_user_time ON solve_session (user_id, created_at);
