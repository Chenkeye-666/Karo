CREATE TABLE IF NOT EXISTS los_profile (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id          INTEGER NOT NULL,
  focus_summary    TEXT NULL,
  weakness_summary TEXT NULL,
  emotion_summary  TEXT NULL,
  review_summary   TEXT NULL,
  last_event_id    INTEGER NULL,
  rebuilt_at       DATETIME NULL,
  created_at       DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at       DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT uk_los_profile_user UNIQUE (user_id),
  FOREIGN KEY (user_id) REFERENCES user_account (id)
);
