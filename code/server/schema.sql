-- Karo 初版数据库结构（MySQL 8 / InnoDB / utf8mb4）
-- 对应 功能实现规格书.md 初版范围；建表后可在 app/__init__.py 启用 db.create_all 或执行本文件。
-- 约定：时间存 UTC（DATETIME(3)）、所有业务查询必须带 user_id 过滤。

CREATE TABLE IF NOT EXISTS user_account (
  id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  phone         VARCHAR(20)  NULL COMMENT '手机号（微信登录未绑定时可为 NULL）',
  nickname      VARCHAR(20)  NOT NULL DEFAULT '',
  avatar_url    VARCHAR(255) NOT NULL DEFAULT '',
  grade         VARCHAR(16)  NOT NULL DEFAULT '',
  major         VARCHAR(32)  NOT NULL DEFAULT '',
  goal          VARCHAR(128) NOT NULL DEFAULT '',
  status        VARCHAR(16)  NOT NULL DEFAULT 'active' COMMENT 'active/locked/deleted',
  last_login_at DATETIME(3)  NULL,
  created_at    DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at    DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_user_phone (phone),
  KEY idx_user_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='账号';

CREATE TABLE IF NOT EXISTS user_profile (
  id                    BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id               BIGINT UNSIGNED NOT NULL,
  personality           JSON NULL COMMENT '性格标签',
  habits                JSON NULL COMMENT '学习习惯',
  aesthetic             JSON NULL COMMENT '审美偏好',
  weakness              JSON NULL COMMENT '弱点标签',
  emotion_tendency      JSON NULL COMMENT '情感倾向',
  questionnaire_version VARCHAR(16) NOT NULL DEFAULT 'v0',
  completed_at          DATETIME(3) NULL,
  show_online           TINYINT(1) NOT NULL DEFAULT 1,
  personalized_rec      TINYINT(1) NOT NULL DEFAULT 1,
  push_enabled          TINYINT(1) NOT NULL DEFAULT 1,
  created_at            DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at            DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_profile_user (user_id),
  CONSTRAINT fk_profile_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='画像与隐私偏好';

CREATE TABLE IF NOT EXISTS user_device (
  id             BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id        BIGINT UNSIGNED NOT NULL,
  device_id      VARCHAR(64) NOT NULL,
  platform       VARCHAR(16) NOT NULL DEFAULT '',
  last_active_at DATETIME(3) NULL,
  revoked_at     DATETIME(3) NULL,
  token_version  INT NOT NULL DEFAULT 1 COMMENT '设备会话版本号，下线递增防重登复活旧 token',
  created_at     DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_device_user (user_id, device_id),
  CONSTRAINT fk_device_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='登录设备';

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

CREATE TABLE IF NOT EXISTS timer_session (
  id              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id         BIGINT UNSIGNED NOT NULL,
  mode            VARCHAR(16) NOT NULL DEFAULT 'pomodoro' COMMENT 'pomodoro/focus/countdown',
  planned_sec     INT           NULL,
  subject_tag     VARCHAR(32) NOT NULL DEFAULT '未分类',
  status          VARCHAR(16) NOT NULL DEFAULT 'ongoing' COMMENT 'ongoing/paused/completed/aborted',
  start_at        DATETIME(3) NOT NULL,
  end_at          DATETIME(3) NULL,
  target_end_at   DATETIME(3) NULL,
  paused_at       DATETIME(3) NULL,
  paused_sec      INT NOT NULL DEFAULT 0,
  duration_sec    INT NULL DEFAULT NULL,
  interrupted     TINYINT(1) NOT NULL DEFAULT 0,
  cutoff_by_max_duration TINYINT(1) NOT NULL DEFAULT 0,
  interrupt_count INT NOT NULL DEFAULT 0,
  created_at      DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at      DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_session_user_status (user_id, status),
  KEY idx_session_user_start (user_id, start_at),
  KEY idx_session_user_status_end (user_id, status, end_at),
  CONSTRAINT fk_session_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='专注会话';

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

CREATE TABLE IF NOT EXISTS twin_profile (
  id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id       BIGINT UNSIGNED NOT NULL,
  avatar_id     VARCHAR(32) NOT NULL DEFAULT 'a1',
  personality   JSON NULL,
  catchphrases  JSON NULL,
  weakness      JSON NULL,
  emotion       VARCHAR(16) NOT NULL DEFAULT 'calm' COMMENT 'happy/calm/anxious/crushed',
  intimacy      INT NOT NULL DEFAULT 0,
  mood_today    VARCHAR(16) NOT NULL DEFAULT '',
  last_daily_login_date VARCHAR(10) NOT NULL DEFAULT '' COMMENT '最近一次 daily_login 计分客户端自然日 YYYY-MM-DD',
  created_at    DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at    DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_twin_user (user_id),
  CONSTRAINT fk_twin_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='学伴配置';

CREATE TABLE IF NOT EXISTS twin_message (
  id         BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id    BIGINT UNSIGNED NOT NULL,
  role       VARCHAR(16) NOT NULL COMMENT 'user/assistant',
  content    TEXT NOT NULL,
  emotion    VARCHAR(16) NOT NULL DEFAULT '',
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_msg_user_time (user_id, created_at),
  KEY idx_msg_user_id (user_id, id),
  CONSTRAINT fk_msg_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='学伴消息';

CREATE TABLE IF NOT EXISTS twin_memory (
  id                BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id           BIGINT UNSIGNED NOT NULL,
  memory_type       VARCHAR(16) NOT NULL DEFAULT 'fact' COMMENT 'weakness/goal/habit/emotion/fact',
  content           VARCHAR(500) NOT NULL,
  content_hash      VARCHAR(64) NOT NULL,
  source_message_id BIGINT UNSIGNED NULL,
  created_at        DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at        DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_memory_user_hash (user_id, content_hash),
  KEY idx_memory_user_time (user_id, created_at),
  CONSTRAINT fk_memory_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='学伴长期记忆';

CREATE TABLE IF NOT EXISTS notification_log (
  id          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id     BIGINT UNSIGNED NOT NULL,
  scene       VARCHAR(32) NOT NULL COMMENT 'care_crushed/encourage_anxious/celebrate_happy/check_in/welcome',
  title       VARCHAR(64) NOT NULL DEFAULT '',
  content     VARCHAR(500) NOT NULL,
  local_date  VARCHAR(10) NOT NULL COMMENT '客户端自然日 YYYY-MM-DD',
  status      VARCHAR(16) NOT NULL DEFAULT 'delivered' COMMENT 'delivered/clicked',
  created_at  DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_notif_user_date (user_id, local_date),
  KEY idx_notif_user_scene_time (user_id, scene, created_at),
  CONSTRAINT fk_notif_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='学伴主动消息与频控日志';

CREATE TABLE IF NOT EXISTS brain_file (
  id           BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id      BIGINT UNSIGNED NOT NULL,
  title        VARCHAR(128) NOT NULL,
  file_type    VARCHAR(16) NOT NULL COMMENT 'pdf/image/word/txt',
  oss_url      VARCHAR(255) NOT NULL DEFAULT '',
  hash         VARCHAR(64) NOT NULL DEFAULT '',
  subject_tag  VARCHAR(32) NOT NULL DEFAULT '未分类',
  parse_status VARCHAR(16) NOT NULL DEFAULT 'parsing' COMMENT 'parsing/ok/failed',
  summary      TEXT NULL,
  deleted_at   DATETIME(3) NULL COMMENT '软删除时间（UTC，NULL 表示未删除）',
  created_at   DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_file_user_hash (user_id, hash),
  CONSTRAINT fk_file_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='智脑文件';

CREATE TABLE IF NOT EXISTS brain_note (
  id         BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id    BIGINT UNSIGNED NOT NULL,
  title      VARCHAR(128) NOT NULL,
  content_md MEDIUMTEXT NOT NULL,
  tags       JSON NULL,
  version    INT NOT NULL DEFAULT 1,
  deleted_at DATETIME(3) NULL COMMENT '软删除时间（UTC，NULL 表示未删除）',
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_note_user_time (user_id, created_at),
  KEY idx_note_user_updated (user_id, updated_at),
  CONSTRAINT fk_note_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='Markdown 笔记';

CREATE TABLE IF NOT EXISTS brain_diary (
  id         BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id    BIGINT UNSIGNED NOT NULL,
  entry_date DATE NOT NULL,
  mood       VARCHAR(16) NOT NULL DEFAULT '',
  content    TEXT NOT NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_diary_user_date (user_id, entry_date),
  CONSTRAINT fk_diary_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='学习日记';

CREATE TABLE IF NOT EXISTS brain_chunk (
  id          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id     BIGINT UNSIGNED NOT NULL,
  source_type VARCHAR(16) NOT NULL COMMENT 'file/note/diary',
  source_id   BIGINT UNSIGNED NOT NULL,
  seq         INT NOT NULL DEFAULT 0,
  content     TEXT NOT NULL,
  created_at  DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_chunk_user_source (user_id, source_type, source_id),
  CONSTRAINT fk_chunk_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='切片（后续 RAG 用）';

CREATE TABLE IF NOT EXISTS solve_session (
  id              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id         BIGINT UNSIGNED NOT NULL,
  subject_tag     VARCHAR(32) NOT NULL DEFAULT '未分类',
  source          VARCHAR(16) NOT NULL DEFAULT 'manual' COMMENT 'photo/manual',
  question_text   TEXT NOT NULL,
  image_url       VARCHAR(255) NOT NULL DEFAULT '',
  solution_steps  JSON NULL,
  final_answer    TEXT NULL,
  knowledge_tags  JSON NULL,
  needs_review    TINYINT(1) NOT NULL DEFAULT 0,
  model           VARCHAR(64) NOT NULL DEFAULT '',
  status          VARCHAR(16) NOT NULL DEFAULT 'solving' COMMENT 'solving/solved/failed/hinting',
  hints           JSON NULL,
  created_at      DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at      DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_solve_user_time (user_id, created_at),
  CONSTRAINT fk_solve_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='解题会话';

CREATE TABLE IF NOT EXISTS wrong_question (
  id              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id         BIGINT UNSIGNED NOT NULL,
  session_id      BIGINT UNSIGNED NULL,
  subject_tag     VARCHAR(32) NOT NULL DEFAULT '未分类',
  question_text   TEXT NOT NULL,
  question_hash   VARCHAR(64) NOT NULL DEFAULT '',
  answer          TEXT NULL,
  knowledge_tags  JSON NULL,
  wrong_reason    VARCHAR(500) NOT NULL DEFAULT '',
  review_status   VARCHAR(16) NOT NULL DEFAULT 'new' COMMENT 'new/reviewed/mastered',
  reviewed_at     DATETIME(3) NULL,
  created_at      DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at      DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_wrong_user_hash (user_id, question_hash),
  KEY idx_wrong_user_status (user_id, review_status),
  KEY idx_wrong_user_subject (user_id, subject_tag),
  CONSTRAINT fk_wrong_user FOREIGN KEY (user_id) REFERENCES user_account (id),
  CONSTRAINT fk_wrong_session FOREIGN KEY (session_id) REFERENCES solve_session (id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='错题本';

CREATE TABLE IF NOT EXISTS solve_ocr_record (
  id                 BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id            BIGINT UNSIGNED NOT NULL,
  image_hash         VARCHAR(64) NOT NULL,
  image_url          VARCHAR(255) NOT NULL DEFAULT '',
  question_text      TEXT NOT NULL,
  uncertain_segments JSON NULL,
  created_at         DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_ocr_user_hash (user_id, image_hash),
  KEY idx_ocr_user_time (user_id, created_at),
  CONSTRAINT fk_ocr_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='拍照识题缓存';

CREATE TABLE IF NOT EXISTS palace_room (
  id         BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id    BIGINT UNSIGNED NOT NULL,
  theme      VARCHAR(32) NOT NULL DEFAULT 'library',
  grid_w     INT NOT NULL DEFAULT 10,
  grid_h     INT NOT NULL DEFAULT 10,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_room_user (user_id),
  CONSTRAINT fk_room_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='宫殿房间';

CREATE TABLE IF NOT EXISTS palace_item (
  id             BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  room_id        BIGINT UNSIGNED NOT NULL,
  user_id        BIGINT UNSIGNED NOT NULL,
  item_type      VARCHAR(32) NOT NULL COMMENT 'bookshelf/desk/box/frame/plant/lamp',
  skin_id        VARCHAR(32) NOT NULL DEFAULT '',
  grid_x         INT NOT NULL DEFAULT 0,
  grid_y         INT NOT NULL DEFAULT 0,
  z_index        INT NOT NULL DEFAULT 0,
  link_type      VARCHAR(16) NOT NULL DEFAULT 'none' COMMENT 'file/note/wrong/none',
  link_id        BIGINT UNSIGNED NULL,
  name           VARCHAR(64) NOT NULL DEFAULT '',
  is_reward      TINYINT(1) NOT NULL DEFAULT 0,
  review_count   INT NOT NULL DEFAULT 0,
  last_review_at DATETIME(3) NULL,
  version        INT NOT NULL DEFAULT 1,
  created_at     DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at     DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_item_slot (room_id, grid_x, grid_y),
  KEY idx_item_user (user_id),
  KEY idx_item_user_link (user_id, link_type, link_id),
  CONSTRAINT fk_item_room FOREIGN KEY (room_id) REFERENCES palace_room (id),
  CONSTRAINT fk_item_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='宫殿物品';

CREATE TABLE IF NOT EXISTS palace_skin (
  skin_id          VARCHAR(32) NOT NULL,
  item_type        VARCHAR(32) NOT NULL,
  image_url        VARCHAR(255) NOT NULL DEFAULT '',
  unlock_condition VARCHAR(128) NOT NULL DEFAULT '',
  PRIMARY KEY (skin_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='物品皮肤字典';

CREATE TABLE IF NOT EXISTS palace_reward_log (
  id               BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id          BIGINT UNSIGNED NOT NULL,
  achievement_code VARCHAR(32) NOT NULL,
  status           VARCHAR(16) NOT NULL DEFAULT 'pending_slot' COMMENT 'granted/pending_slot',
  item_id          BIGINT UNSIGNED NULL,
  granted_at       DATETIME(3) NULL,
  created_at       DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_reward_user_code (user_id, achievement_code),
  KEY idx_reward_user (user_id),
  CONSTRAINT fk_reward_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='宫殿奖励发放日志';

CREATE TABLE IF NOT EXISTS ai_daily_quota (
  user_id    BIGINT UNSIGNED NOT NULL,
  quota_date VARCHAR(10) NOT NULL COMMENT '服务端 UTC 日 YYYY-MM-DD',
  scope      VARCHAR(16) NOT NULL DEFAULT 'llm' COMMENT 'llm/ocr',
  used_count INT NOT NULL DEFAULT 0,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (user_id, quota_date, scope),
  KEY idx_quota_date (quota_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='单用户每日 AI 调用额度计数';

-- =====================================================================
-- V0.3 新增表（迁移 026–029；后续后端 C 新增迁移请从 030_* 起编）
-- =====================================================================

CREATE TABLE IF NOT EXISTS brain_flashcard (
  id             BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id        BIGINT UNSIGNED NOT NULL,
  source_type    VARCHAR(16) NOT NULL DEFAULT 'manual' COMMENT 'manual/file/note',
  source_id      BIGINT UNSIGNED NULL,
  subject_tag    VARCHAR(32) NOT NULL DEFAULT '未分类',
  front          VARCHAR(500) NOT NULL,
  back           TEXT NOT NULL,
  ease_factor    INT NOT NULL DEFAULT 250 COMMENT 'SM-2 难度因子×100（250=2.50，下限130，上限300）',
  interval_days  INT NOT NULL DEFAULT 0,
  repetitions    INT NOT NULL DEFAULT 0,
  due_at         DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  last_review_at DATETIME(3) NULL,
  deleted_at     DATETIME(3) NULL,
  created_at     DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at     DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_flashcard_user_due (user_id, due_at),
  KEY idx_flashcard_user_source (user_id, source_type, source_id),
  CONSTRAINT fk_flashcard_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='智脑 SM-2 间隔复习闪卡';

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

CREATE TABLE IF NOT EXISTS los_event (
  id             BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id        BIGINT UNSIGNED NOT NULL,
  event_name     VARCHAR(64) NOT NULL,
  event_id       VARCHAR(64) NOT NULL,
  source_module  VARCHAR(16) NOT NULL COMMENT 'account/timer/twin/brain/solve/palace',
  schema_version VARCHAR(16) NOT NULL DEFAULT 'v1',
  payload        JSON NULL,
  occurred_at    DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_at     DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_los_event_dedup (user_id, event_name, event_id),
  KEY idx_los_event_user_time (user_id, occurred_at),
  CONSTRAINT fk_los_event_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='LOS 轻量同库学习事件日志（幂等汇聚）';

CREATE TABLE IF NOT EXISTS los_profile (
  id               BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id          BIGINT UNSIGNED NOT NULL,
  focus_summary    JSON NULL,
  weakness_summary JSON NULL,
  emotion_summary  JSON NULL,
  review_summary   JSON NULL,
  last_event_id    BIGINT UNSIGNED NULL,
  rebuilt_at       DATETIME(3) NULL,
  created_at       DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at       DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_los_profile_user (user_id),
  CONSTRAINT fk_los_profile_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='LOS 统一学情画像投影（只读聚合，可事件重放重建）';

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

CREATE TABLE IF NOT EXISTS los_signal (
  id             BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id        BIGINT UNSIGNED NOT NULL,
  rule_code      VARCHAR(64) NOT NULL,
  source         VARCHAR(16) NOT NULL DEFAULT 'rule' COMMENT 'rule/ai',
  target_module  VARCHAR(16) NOT NULL COMMENT 'twin/timer/brain/solve/palace',
  signal_type    VARCHAR(32) NOT NULL,
  title          VARCHAR(128) NOT NULL,
  content        VARCHAR(500) NOT NULL,
  action_payload JSON NULL,
  evidence       JSON NULL,
  priority       INT NOT NULL DEFAULT 50,
  status         VARCHAR(16) NOT NULL DEFAULT 'pending' COMMENT 'pending/delivered/accepted/dismissed/completed/expired',
  dedup_key      VARCHAR(64) NOT NULL,
  expires_at     DATETIME(3) NULL,
  delivered_at   DATETIME(3) NULL,
  created_at     DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at     DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_los_signal_user_dedup (user_id, dedup_key),
  KEY idx_los_signal_user_status (user_id, status, created_at),
  KEY idx_los_signal_user_target (user_id, target_module, status),
  CONSTRAINT fk_los_signal_user FOREIGN KEY (user_id) REFERENCES user_account (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='LOS 决策信号与跨模块反哺记录（V1.0）';

CREATE TABLE IF NOT EXISTS los_signal_feedback (
  id         BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id    BIGINT UNSIGNED NOT NULL,
  signal_id  BIGINT UNSIGNED NOT NULL,
  action     VARCHAR(16) NOT NULL COMMENT 'accepted/dismissed/completed',
  note       VARCHAR(200) NOT NULL DEFAULT '',
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_los_feedback_user_signal (user_id, signal_id),
  KEY idx_los_feedback_user_time (user_id, created_at),
  CONSTRAINT fk_los_feedback_user FOREIGN KEY (user_id) REFERENCES user_account (id),
  CONSTRAINT fk_los_feedback_signal FOREIGN KEY (signal_id) REFERENCES los_signal (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='LOS 信号采纳闭环反馈（V1.0）';

-- 迁移版本表与基线预置：新库建表即登记已内置的全部迁移版本，后续新增迁移可直接幂等运行 scripts/migrate.py
CREATE TABLE IF NOT EXISTS schema_migration (
  version    VARCHAR(64) NOT NULL,
  applied_at DATETIME(3) NOT NULL,
  PRIMARY KEY (version)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='数据库迁移版本记录';

INSERT IGNORE INTO schema_migration (version, applied_at) VALUES
  ('001_planned_sec', CURRENT_TIMESTAMP(3)),
  ('002_twin_msg_user_id_idx', CURRENT_TIMESTAMP(3)),
  ('003_solve_needs_review', CURRENT_TIMESTAMP(3)),
  ('004_solve_updated_at', CURRENT_TIMESTAMP(3)),
  ('005_wrong_subject_tag', CURRENT_TIMESTAMP(3)),
  ('006_wrong_question_hash', CURRENT_TIMESTAMP(3)),
  ('007_wrong_subject_idx', CURRENT_TIMESTAMP(3)),
  ('008_wrong_hash_uk', CURRENT_TIMESTAMP(3)),
  ('009_timer_status_end_idx', CURRENT_TIMESTAMP(3)),
  ('010_unify_subject_tag', CURRENT_TIMESTAMP(3)),
  ('011_user_oauth', CURRENT_TIMESTAMP(3)),
  ('012_user_phone_nullable', CURRENT_TIMESTAMP(3)),
  ('013_ai_daily_quota', CURRENT_TIMESTAMP(3)),
  ('014_device_token_version', CURRENT_TIMESTAMP(3)),
  ('015_brain_file_deleted_at', CURRENT_TIMESTAMP(3)),
  ('016_brain_note_deleted_at', CURRENT_TIMESTAMP(3)),
  ('017_brain_note_user_updated_idx', CURRENT_TIMESTAMP(3)),
  ('018_twin_daily_login_date', CURRENT_TIMESTAMP(3)),
  ('019_twin_memory', CURRENT_TIMESTAMP(3)),
  ('020_notification_log', CURRENT_TIMESTAMP(3)),
  ('021_palace_item_link_idx', CURRENT_TIMESTAMP(3)),
  ('022_solve_session_model_width', CURRENT_TIMESTAMP(3)),
  ('023_create_solve_ocr_record', CURRENT_TIMESTAMP(3)),
  ('024_solve_session_hints', CURRENT_TIMESTAMP(3)),
  ('025_palace_reward_log', CURRENT_TIMESTAMP(3)),
  ('026_brain_flashcard', CURRENT_TIMESTAMP(3)),
  ('027_data_subject_request', CURRENT_TIMESTAMP(3)),
  ('028_los_event', CURRENT_TIMESTAMP(3)),
  ('029_los_profile', CURRENT_TIMESTAMP(3)),
  ('030_los_rule', CURRENT_TIMESTAMP(3)),
  ('031_los_signal', CURRENT_TIMESTAMP(3)),
  ('032_los_signal_feedback', CURRENT_TIMESTAMP(3)),
  ('033_timer_session_user_fk', CURRENT_TIMESTAMP(3)),
  ('034_timer_checkin_user_fk', CURRENT_TIMESTAMP(3));
