-- 老库（001–032）没有 timer_checkin 表，故用 CREATE TABLE IF NOT EXISTS 同时补表与补外键
-- 表已存在时该语句幂等无副作用（存在形态由 schema.sql 保证已含 fk_checkin_user）
CREATE TABLE IF NOT EXISTS timer_checkin (
  id           BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id      BIGINT UNSIGNED NOT NULL,
  checkin_date DATE NOT NULL,
  streak       INT NOT NULL DEFAULT 1,
  total_days   INT NOT NULL DEFAULT 1,
  created_at   DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at   DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_checkin_user_date (user_id, checkin_date),
  CONSTRAINT fk_checkin_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='每日签到与连签';
