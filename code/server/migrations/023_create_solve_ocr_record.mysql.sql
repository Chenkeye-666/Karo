CREATE TABLE IF NOT EXISTS solve_ocr_record (
  id                 BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id            BIGINT UNSIGNED NOT NULL,
  image_hash         VARCHAR(64) NOT NULL,
  image_url          VARCHAR(255) NOT NULL DEFAULT '',
  question_text      TEXT NOT NULL,
  uncertain_segments JSON NULL,
  created_at         DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_ocr_user_hash (user_id, image_hash),
  KEY idx_ocr_user_time (user_id, created_at),
  CONSTRAINT fk_ocr_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='拍照识题缓存';
