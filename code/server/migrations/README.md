# 数据库迁移

老库升级用 `code/server/scripts/migrate.py` 执行 `code/server/migrations/*.<方言>.sql`；由最新 `schema.sql` 建出的新库会自动创建 `schema_migration` 表并预置内置基线版本，之后新增迁移时可直接幂等运行 `scripts/migrate.py`。

## 规则

1. **一个迁移文件只放一条 DDL**：MySQL 的 DDL 隐式提交，同一文件里第二条若失败，第一条已生效但版本未登记，重跑会重复建列/索引导致报错。
2. **基线同步**：新增迁移并在 `schema.sql` 同步更新后，需在 `schema.sql` 末尾的 `INSERT IGNORE INTO schema_migration` 中登记该版本号；对由旧版 `schema.sql` 建出但尚无 `schema_migration` 记录的库，先执行 `--stamp <已含版本>` 再运行迁移。
3. **双库并发与 SQLite 列修改约定**：MySQL 迁移执行时自动通过 `GET_LOCK` 互斥防多进程并发冲突；SQLite 不支持 `ALTER TABLE ... MODIFY COLUMN`（如改可空约束），应在 `scripts/migrate.py` 编写幂等前置钩子执行安全表重建并校验 `PRAGMA foreign_key_check == []`（参考 `012_user_phone_nullable`）。

## 已落地迁移清单（001–034）

- `001`–`009`（V0.1）：`planned_sec`、`twin_msg_user_id_idx`、`solve_needs_review`、`solve_updated_at`、`wrong_subject_tag`、`wrong_question_hash`、`wrong_subject_idx`、`wrong_hash_uk`（含前置非空回填与去重钩子）、`timer_status_end_idx`。
- `010_unify_subject_tag`（V0.2）：全站 4 表统一 9 科字典（`'高数' → '数学'`、空值/未知降级 `'未分类'`，含前置 `TRIM` 钩子）。
- `011_user_oauth`（V0.2）：新建第三方 OAuth 绑定表 `user_oauth`（`UNIQUE(provider, openid)`）。
- `012_user_phone_nullable`（V0.2）：`user_account.phone` 改可空支持个人主体微信登录（SQLite 走安全表重建钩子）。
- `013_ai_daily_quota`（V0.2）：新建单用户每日 AI/OCR 配额持久化表 `ai_daily_quota`（`PK(user_id, quota_date, scope)`）。
- `014_device_token_version`（V0.2）：`user_device` 新增 `token_version` 支持下线吊销防重登复活旧 JWT。
- `015_brain_file_deleted_at`（V0.2）：`brain_file` 新增 `deleted_at` 软删除时间。
- `016_brain_note_deleted_at`（V0.2）：`brain_note` 新增 `deleted_at` 软删除时间。
- `017_brain_note_user_updated_idx`（V0.2）：`brain_note` 新增 `idx_note_user_updated (user_id, updated_at)` 支撑笔记列表按最近更新倒序分页。
- `018_twin_daily_login_date`（V0.2）：`twin_profile` 新增 `last_daily_login_date` 支撑学伴每日登录亲密度幂等。
- `019_twin_memory`（V0.3）：新建学伴长期记忆表 `twin_memory`（`UNIQUE(user_id, content_hash)`）。
- `020_notification_log`（V0.3）：新建学伴主动消息与频控日志表 `notification_log`。
- `021_palace_item_link_idx`（V0.2）：`palace_item` 新增复合索引 `idx_item_user_link (user_id, link_type, link_id)` 支撑跨模块删除自动解绑。
- `022_solve_session_model_width`（V0.2）：`solve_session.model` 扩列至 `VARCHAR(64)`（SQLite 走安全表重建钩子并校验保留 `fk_solve_user` 外键）。
- `023_create_solve_ocr_record`（V0.2）：新建拍照识题缓存表 `solve_ocr_record`（`UNIQUE(user_id, image_hash)` 支撑同图去重缓存）。
- `024_solve_session_hints`（V0.2）：`solve_session` 新增 `hints` JSON 列支撑 `SLV-07` 3 层引导式提示缓存。
- `025_palace_reward_log`（V0.2）：新建宫殿奖励发放日志表 `palace_reward_log`（`UNIQUE(user_id, achievement_code)` 支撑 `PLS-06` 单调奖励与 `pending_slot` 补发）。
- `026_brain_flashcard`（V0.3）：新建智脑 SM-2 间隔复习闪卡表 `brain_flashcard`。
- `027_data_subject_request`（V0.3）：新建个人数据导出与 7 天冷静期注销申请表 `data_subject_request`。
- `028_los_event`（V0.3）：新建 LOS 轻量同库学习事件日志表 `los_event`（`UNIQUE(user_id, event_name, event_id)`）。
- `029_los_profile`（V0.3）：新建 LOS 统一学情画像投影表 `los_profile`（`UNIQUE(user_id)`）。
- `030_los_rule`（V1.0）：新建 LOS 全局决策规则字典表 `los_rule`（`UNIQUE(code)`）。
- `031_los_signal`（V1.0）：新建 LOS 决策信号与跨模块反哺记录表 `los_signal`（`UNIQUE(user_id, dedup_key)`）。
- `032_los_signal_feedback`（V1.0）：新建 LOS 信号采纳闭环反馈表 `los_signal_feedback`（`UNIQUE(user_id, signal_id)`）。
- `033_timer_session_user_fk`（V1.0）：`timer_session` 补 `fk_session_user` 外键 `user_id → user_account(id)`（SQLite 走安全表重建钩子）。
- `034_timer_checkin_user_fk`（V1.0）：`timer_checkin` 补 `fk_checkin_user` 外键 `user_id → user_account(id)`（SQLite 走安全表重建钩子）。

## 用法

```bash
# 默认取 Config.SQLALCHEMY_DATABASE_URI，按方言执行
python scripts/migrate.py

# 指定数据库 / 预览
python scripts/migrate.py --db-url mysql+pymysql://user:pass@host/db
python scripts/migrate.py --dry-run

# 基线标记（不执行 DDL，仅登记 schema_migration）
python scripts/migrate.py --stamp head
python scripts/migrate.py --stamp 001_planned_sec
```

## 文件命名

`<序号>_<名称>.<方言>.sql`，如 `001_planned_sec.mysql.sql` / `001_planned_sec.sqlite.sql`；版本号即 `序号_名称`（≤64 字符），记录在 `schema_migration` 表。
