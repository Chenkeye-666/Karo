CREATE TABLE IF NOT EXISTS los_event (
  id             BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id        BIGINT UNSIGNED NOT NULL,
  event_name     VARCHAR(64) NOT NULL,
  event_id       VARCHAR(64) NOT NULL,
  source_module  VARCHAR(16) NOT NULL COMMENT 'account/timer/twin/brain/solve/palace',
  schema_version VARCHAR(16) NOT NULL DEFAULT 'v1',
  payload        JSON NULL,
  occurred_at    DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_at     DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_los_event_dedup (user_id, event_name, event_id),
  KEY idx_los_event_user_time (user_id, occurred_at),
  CONSTRAINT fk_los_event_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='LOS 轻量同库学习事件日志（幂等汇聚）';
