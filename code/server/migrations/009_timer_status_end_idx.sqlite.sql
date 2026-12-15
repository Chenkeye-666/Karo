CREATE INDEX IF NOT EXISTS idx_session_user_status_end ON timer_session (user_id, status, end_at);
