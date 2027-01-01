CREATE TABLE IF NOT EXISTS los_signal_feedback (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id    INTEGER NOT NULL,
  signal_id  INTEGER NOT NULL,
  action     VARCHAR(16) NOT NULL,
  note       VARCHAR(200) NOT NULL DEFAULT '',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT uk_los_feedback_user_signal UNIQUE (user_id, signal_id),
  FOREIGN KEY (user_id) REFERENCES user_account (id),
  FOREIGN KEY (signal_id) REFERENCES los_signal (id)
);
