CREATE TABLE IF NOT EXISTS data_subject_request (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id        INTEGER NOT NULL,
  request_type   VARCHAR(16) NOT NULL,
  status         VARCHAR(16) NOT NULL DEFAULT 'pending',
  reason         VARCHAR(200) NOT NULL DEFAULT '',
  scheduled_at   DATETIME NULL,
  completed_at   DATETIME NULL,
  cancelled_at   DATETIME NULL,
  result_summary TEXT NULL,
  created_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (user_id) REFERENCES user_account (id)
);
