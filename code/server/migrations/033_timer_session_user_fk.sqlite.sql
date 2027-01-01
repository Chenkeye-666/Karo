-- SQLite 不支持 ALTER TABLE ADD CONSTRAINT，前置钩子已安全重建 timer_session 补 fk_session_user 外键；本句幂等确保索引存在
CREATE INDEX IF NOT EXISTS idx_session_user_status ON timer_session (user_id, status);
