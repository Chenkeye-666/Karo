CREATE TABLE IF NOT EXISTS los_rule (
  id               BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  code             VARCHAR(64) NOT NULL,
  name             VARCHAR(64) NOT NULL,
  description      VARCHAR(255) NOT NULL DEFAULT '',
  target_module    VARCHAR(16) NOT NULL COMMENT 'twin/timer/brain/solve/palace',
  signal_type      VARCHAR(32) NOT NULL,
  condition_config JSON NULL,
  cooldown_hours   INT NOT NULL DEFAULT 24,
  daily_limit      INT NOT NULL DEFAULT 1,
  priority         INT NOT NULL DEFAULT 50,
  enabled          TINYINT(1) NOT NULL DEFAULT 1,
  created_at       DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at       DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_los_rule_code (code),
  KEY idx_los_rule_enabled_priority (enabled, priority)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='LOS 决策规则字典（V1.0 全局内置规则与频控参数）';
