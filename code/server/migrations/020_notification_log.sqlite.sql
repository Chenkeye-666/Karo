CREATE TABLE IF NOT EXISTS notification_log (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id     INTEGER NOT NULL,
  scene       VARCHAR(32) NOT NULL,
  title       VARCHAR(64) NOT NULL DEFAULT '',
  content     VARCHAR(500) NOT NULL,
  local_date  VARCHAR(10) NOT NULL,
  status      VARCHAR(16) NOT NULL DEFAULT 'delivered',
  created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (user_id) REFERENCES user_account (id)
);
