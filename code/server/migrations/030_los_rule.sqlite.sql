CREATE TABLE IF NOT EXISTS los_rule (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  code             VARCHAR(64) NOT NULL,
  name             VARCHAR(64) NOT NULL,
  description      VARCHAR(255) NOT NULL DEFAULT '',
  target_module    VARCHAR(16) NOT NULL,
  signal_type      VARCHAR(32) NOT NULL,
  condition_config TEXT NULL,
  cooldown_hours   INTEGER NOT NULL DEFAULT 24,
  daily_limit      INTEGER NOT NULL DEFAULT 1,
  priority         INTEGER NOT NULL DEFAULT 50,
  enabled          INTEGER NOT NULL DEFAULT 1,
  created_at       DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at       DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT uk_los_rule_code UNIQUE (code)
);
