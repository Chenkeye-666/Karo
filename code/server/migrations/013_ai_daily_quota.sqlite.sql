CREATE TABLE IF NOT EXISTS ai_daily_quota (
  user_id    INTEGER NOT NULL,
  quota_date VARCHAR(10) NOT NULL,
  scope      VARCHAR(16) NOT NULL DEFAULT 'llm',
  used_count INTEGER NOT NULL DEFAULT 0,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (user_id, quota_date, scope)
);
