ALTER TABLE timer_session ADD CONSTRAINT fk_session_user FOREIGN KEY (user_id) REFERENCES user_account (id);
