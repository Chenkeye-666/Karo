CREATE TABLE IF NOT EXISTS los_profile (
  id               BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id          BIGINT UNSIGNED NOT NULL,
  focus_summary    JSON NULL,
  weakness_summary JSON NULL,
  emotion_summary  JSON NULL,
  review_summary   JSON NULL,
  last_event_id    BIGINT UNSIGNED NULL,
  rebuilt_at       DATETIME(3) NULL,
  created_at       DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at       DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_los_profile_user (user_id),
  CONSTRAINT fk_los_profile_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='LOS 统一学情画像投影（只读聚合，可事件重放重建）';
