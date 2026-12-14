ALTER TABLE timer_session ADD KEY idx_session_user_status_end (user_id, status, end_at);
