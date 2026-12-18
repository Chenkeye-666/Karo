# account — 账号与画像

负责人：B ｜ 分支：`backend-a` ｜ 接口：8 个（已全部实现）

- 职责：身份底座：验证码登录/建档、资料、25 题画像问卷与重测、隐私偏好、登录设备列表；所有模块的 userId 都来自本模块签发的 JWT。
- 功能：ACC-01/03（W1，已合入 `main` PR #6）、ACC-04/05/06/07（W2，已合入 `main` PR #27；审查加固 PR #36）
- 数据表：`user_account`、`user_profile`、`user_device`（DDL 见 `server/schema.sql`）
- 问卷规范：25 题目录、校验与聚合规则见 `questionnaire.py`（对应《注册画像问卷》Q1-Q25）
- 依赖：无上游；对外提供 `ensure_active_user(user_id)` 供各模块校验账号状态，以及 `/account/me`、`/account/profile`、只读画像快照给 `twin`/`brain`/`palace`。
