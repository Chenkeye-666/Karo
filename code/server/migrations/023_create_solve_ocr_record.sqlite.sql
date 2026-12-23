CREATE TABLE IF NOT EXISTS solve_ocr_record (
  id                 INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id            INTEGER NOT NULL,
  image_hash         VARCHAR(64) NOT NULL,
  image_url          VARCHAR(255) NOT NULL DEFAULT '',
  question_text      TEXT NOT NULL,
  uncertain_segments TEXT NULL,
  created_at         DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT uk_ocr_user_hash UNIQUE (user_id, image_hash),
  FOREIGN KEY (user_id) REFERENCES user_account (id)
);
