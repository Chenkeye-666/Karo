CREATE TABLE IF NOT EXISTS brain_flashcard (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id        INTEGER NOT NULL,
  source_type    VARCHAR(16) NOT NULL DEFAULT 'manual',
  source_id      INTEGER NULL,
  subject_tag    VARCHAR(32) NOT NULL DEFAULT '未分类',
  front          VARCHAR(500) NOT NULL,
  back           TEXT NOT NULL,
  ease_factor    INTEGER NOT NULL DEFAULT 250,
  interval_days  INTEGER NOT NULL DEFAULT 0,
  repetitions    INTEGER NOT NULL DEFAULT 0,
  due_at         DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  last_review_at DATETIME NULL,
  deleted_at     DATETIME NULL,
  created_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (user_id) REFERENCES user_account (id)
);
