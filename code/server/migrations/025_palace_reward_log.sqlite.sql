CREATE TABLE IF NOT EXISTS palace_reward_log (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id          INTEGER NOT NULL,
  achievement_code VARCHAR(32) NOT NULL,
  status           VARCHAR(16) NOT NULL DEFAULT 'pending_slot',
  item_id          INTEGER NULL,
  granted_at       DATETIME NULL,
  created_at       DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT uk_reward_user_code UNIQUE (user_id, achievement_code),
  FOREIGN KEY (user_id) REFERENCES user_account (id)
);
