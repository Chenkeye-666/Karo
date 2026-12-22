CREATE TABLE IF NOT EXISTS notification_log (
  id          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id     BIGINT UNSIGNED NOT NULL,
  scene       VARCHAR(32) NOT NULL COMMENT 'care_crushed/encourage_anxious/celebrate_happy/check_in/welcome',
  title       VARCHAR(64) NOT NULL DEFAULT '',
  content     VARCHAR(500) NOT NULL,
  local_date  VARCHAR(10) NOT NULL COMMENT '客户端自然日 YYYY-MM-DD',
  status      VARCHAR(16) NOT NULL DEFAULT 'delivered' COMMENT 'delivered/clicked',
  created_at  DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_notif_user_date (user_id, local_date),
  KEY idx_notif_user_scene_time (user_id, scene, created_at),
  CONSTRAINT fk_notif_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='学伴主动消息与频控日志';
