CREATE TABLE IF NOT EXISTS twin_memory (
  id                INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id           INTEGER NOT NULL,
  memory_type       VARCHAR(16) NOT NULL DEFAULT 'fact',
  content           VARCHAR(500) NOT NULL,
  content_hash      VARCHAR(64) NOT NULL,
  source_message_id INTEGER NULL,
  created_at        DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at        DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT uk_memory_user_hash UNIQUE (user_id, content_hash),
  FOREIGN KEY (user_id) REFERENCES user_account (id)
);
