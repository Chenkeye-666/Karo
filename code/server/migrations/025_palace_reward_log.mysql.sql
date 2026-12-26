CREATE TABLE IF NOT EXISTS palace_reward_log (
  id               BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id          BIGINT UNSIGNED NOT NULL,
  achievement_code VARCHAR(32) NOT NULL,
  status           VARCHAR(16) NOT NULL DEFAULT 'pending_slot' COMMENT 'granted/pending_slot',
  item_id          BIGINT UNSIGNED NULL,
  granted_at       DATETIME(3) NULL,
  created_at       DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_reward_user_code (user_id, achievement_code),
  KEY idx_reward_user (user_id),
  CONSTRAINT fk_reward_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='宫殿奖励发放日志';
