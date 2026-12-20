# account — 账号与画像

负责人：B ｜ 分支：`backend-a` ｜ 接口：10 个（全部已实现并合入 `main`）

- 职责：身份底座：手机号验证码登录/建档、个人主体微信小程序一键登录（`wx.login` + `jscode2session`）、资料维护、25 题画像问卷与重测、隐私偏好、登录设备列表与下线吊销；所有模块的 userId 都来自本模块签发的 JWT。
- 功能：ACC-01/03（W1，PR #6）、ACC-04/05/06/07 列表（W2，PR #27；审查加固 PR #36）、ACC-02 个人主体微信登录（V0.2 W5，PR #49）、ACC-07 设备下线与 JWT `token_version` 吊销（V0.2 W5，PR #51，均已合入 `main` 并上线测试服）
- 数据表：`user_account`（`012` 迁移改 `phone` 可空）、`user_profile`、`user_device`（`014` 迁移增 `token_version`）、`user_oauth`（`011` 迁移新增，DDL 见 `server/schema.sql`）
- 问卷规范：25 题目录、校验与聚合规则见 `questionnaire.py`（对应《注册画像问卷》Q1-Q25）
- 依赖：无上游；对外提供 `ensure_active_user(user_id)` 供各模块校验账号状态，以及 `/account/me`、`/account/profile`、只读画像快照给 `twin`/`brain`/`palace`。
