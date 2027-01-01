ALTER TABLE timer_checkin ADD CONSTRAINT fk_checkin_user FOREIGN KEY (user_id) REFERENCES user_account (id);
