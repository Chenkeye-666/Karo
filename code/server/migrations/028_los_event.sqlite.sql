CREATE TABLE IF NOT EXISTS los_event (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id        INTEGER NOT NULL,
  event_name     VARCHAR(64) NOT NULL,
  event_id       VARCHAR(64) NOT NULL,
  source_module  VARCHAR(16) NOT NULL,
  schema_version VARCHAR(16) NOT NULL DEFAULT 'v1',
  payload        TEXT NULL,
  occurred_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  created_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT uk_los_event_dedup UNIQUE (user_id, event_name, event_id),
  FOREIGN KEY (user_id) REFERENCES user_account (id)
);
