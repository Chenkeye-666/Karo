CREATE TABLE IF NOT EXISTS twin_memory (
  id                BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id           BIGINT UNSIGNED NOT NULL,
  memory_type       VARCHAR(16) NOT NULL DEFAULT 'fact' COMMENT 'weakness/goal/habit/emotion/fact',
  content           VARCHAR(500) NOT NULL,
  content_hash      VARCHAR(64) NOT NULL,
  source_message_id BIGINT UNSIGNED NULL,
  created_at        DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at        DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_memory_user_hash (user_id, content_hash),
  KEY idx_memory_user_time (user_id, created_at),
  CONSTRAINT fk_memory_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='学伴长期记忆';
