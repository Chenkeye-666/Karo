# account — 账号与画像

负责人：B ｜ 分支：`backend-a` ｜ 接口：14 个（全部已实现并合入 `main`）

- 职责：身份底座：手机号验证码登录/建档、个人主体微信小程序一键登录（`wx.login` + `jscode2session`）、资料维护、25 题画像问卷与重测、隐私偏好、登录设备列表与下线吊销、个人学习数据脱敏导出与 7 天冷静期注销；所有模块的 userId 都来自本模块签发的 JWT。
- 功能：ACC-01/03（W1，PR #6）、ACC-04/05/06/07 列表（W2，PR #27/#36）、ACC-02 微信登录（V0.2，PR #49）、ACC-07 设备下线与 `token_version` 吊销（V0.2，PR #51）、ACC-08 数据导出与冷静期注销 4 端点（V0.3，PR #65 `fd99aa4`；六模块只读导出钩子于 PR #67 `dec4a7c` 全闭环，均已上线测试服）
- 数据表：`user_account`（`012` 改 `phone` 可空）、`user_profile`、`user_device`（`014` 增 `token_version`）、`user_oauth`（`011`）、`data_subject_request`（`027`，DDL 见 `server/schema.sql`）
- 问卷规范：25 题目录、校验与聚合规则见 `questionnaire.py`（对应《注册画像问卷》Q1-Q25）
- 依赖：无上游；对外提供 `ensure_active_user(user_id)` 与只读画像快照给各模块；`ACC-08` 导出调用全部 5 个业务模块的只读 `export_user_data(user_id)` 钩子（绝不触发跨模块写副作用，`pending_modules == []`）。
