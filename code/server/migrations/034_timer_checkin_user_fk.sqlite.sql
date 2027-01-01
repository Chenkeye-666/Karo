-- SQLite 不支持 ALTER TABLE ADD CONSTRAINT，前置钩子已安全重建 timer_checkin 补 fk_checkin_user 外键；本句幂等确保唯一约束存在
CREATE UNIQUE INDEX IF NOT EXISTS uk_checkin_user_date ON timer_checkin (user_id, checkin_date);
