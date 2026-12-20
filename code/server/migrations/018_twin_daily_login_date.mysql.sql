ALTER TABLE twin_profile ADD COLUMN last_daily_login_date VARCHAR(10) NOT NULL DEFAULT '' COMMENT '最近一次 daily_login 计分客户端自然日 YYYY-MM-DD';
