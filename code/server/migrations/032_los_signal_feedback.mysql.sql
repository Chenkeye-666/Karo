CREATE TABLE IF NOT EXISTS los_signal_feedback (
  id         BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id    BIGINT UNSIGNED NOT NULL,
  signal_id  BIGINT UNSIGNED NOT NULL,
  action     VARCHAR(16) NOT NULL COMMENT 'accepted/dismissed/completed',
  note       VARCHAR(200) NOT NULL DEFAULT '',
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_los_feedback_user_signal (user_id, signal_id),
  KEY idx_los_feedback_user_time (user_id, created_at),
  CONSTRAINT fk_los_feedback_user FOREIGN KEY (user_id) REFERENCES user_account (id),
  CONSTRAINT fk_los_feedback_signal FOREIGN KEY (signal_id) REFERENCES los_signal (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='LOS 信号采纳闭环反馈（V1.0）';
