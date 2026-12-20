-- V0.2 ACC-02：第三方登录绑定表（个人主体微信小程序 wx.login openid 登录）
CREATE TABLE IF NOT EXISTS user_oauth (
  id         BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id    BIGINT UNSIGNED NOT NULL,
  provider   VARCHAR(16) NOT NULL DEFAULT 'wechat' COMMENT 'wechat',
  openid     VARCHAR(64) NOT NULL,
  unionid    VARCHAR(64) NOT NULL DEFAULT '',
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_oauth_provider_openid (provider, openid),
  KEY idx_oauth_user (user_id),
  CONSTRAINT fk_oauth_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='第三方登录绑定';
