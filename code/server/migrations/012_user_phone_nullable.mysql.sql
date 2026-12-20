-- V0.2 ACC-02：个人主体微信登录不强依赖手机号，允许 user_account.phone 为 NULL（MySQL UNIQUE 允许多个 NULL）
ALTER TABLE user_account MODIFY COLUMN phone VARCHAR(20) NULL COMMENT '手机号（微信登录未绑定时可为 NULL）';
