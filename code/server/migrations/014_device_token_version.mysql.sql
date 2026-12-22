ALTER TABLE user_device ADD COLUMN token_version INT NOT NULL DEFAULT 1 COMMENT '设备会话版本号，下线递增防重登复活旧 token';
