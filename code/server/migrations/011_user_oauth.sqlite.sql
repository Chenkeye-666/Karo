-- V0.2 ACC-02：第三方登录绑定表（SQLite 版）
CREATE TABLE IF NOT EXISTS user_oauth (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id    INTEGER NOT NULL,
  provider   VARCHAR(16) NOT NULL DEFAULT 'wechat',
  openid     VARCHAR(64) NOT NULL,
  unionid    VARCHAR(64) NOT NULL DEFAULT '',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT uk_oauth_provider_openid UNIQUE (provider, openid),
  FOREIGN KEY (user_id) REFERENCES user_account (id)
);
