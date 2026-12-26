CREATE TABLE IF NOT EXISTS data_subject_request (
  id             BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id        BIGINT UNSIGNED NOT NULL,
  request_type   VARCHAR(16) NOT NULL COMMENT 'export/delete',
  status         VARCHAR(16) NOT NULL DEFAULT 'pending' COMMENT 'pending/cooling_off/ready/completed/cancelled',
  reason         VARCHAR(200) NOT NULL DEFAULT '',
  scheduled_at   DATETIME(3) NULL COMMENT '注销 7 天冷静期到期 UTC 时间',
  completed_at   DATETIME(3) NULL,
  cancelled_at   DATETIME(3) NULL,
  result_summary JSON NULL COMMENT '仅存脱敏汇总元信息，绝不存原始内容或凭证',
  created_at     DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at     DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_dsr_user_type_status (user_id, request_type, status),
  CONSTRAINT fk_dsr_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='账号数据导出与冷静期注销申请';
