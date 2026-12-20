CREATE TABLE IF NOT EXISTS ai_daily_quota (
  user_id    BIGINT UNSIGNED NOT NULL,
  quota_date VARCHAR(10) NOT NULL COMMENT '服务端 UTC 日 YYYY-MM-DD',
  scope      VARCHAR(16) NOT NULL DEFAULT 'llm' COMMENT 'llm/ocr',
  used_count INT NOT NULL DEFAULT 0,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (user_id, quota_date, scope),
  KEY idx_quota_date (quota_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='单用户每日 AI 调用额度计数';
