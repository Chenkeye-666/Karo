# twin — 数字孪生（学伴）

负责人：B ｜ 分支：`backend-a` ｜ 接口：10 个（全部已实现并合入 `main`）

- 职责：形象选择、流式对话（情绪否定前缀防误标 + 近 10 轮上下文 + `<memory>` 长期记忆自动注入）、长期记忆提炼/BM25+ 检索/分页管理与单条删除、情绪感知主动关怀与多维频控、独立情绪查询、亲密度（含 `daily_login` 自然日单调递增幂等）、历史会话。
- 功能：TWN-02/03/05(对话)/07/08（V0.1，PR #32/#45）；TWN-05 `GET /twin/mood` 与 TWN-07 `daily_login` 幂等（V0.2，PR #53）；TWN-04 `POST /twin/memory/search` 与 TWN-06 `GET /twin/proactive`（PR #55）；TWN-04 `GET /twin/memories` 与 `DELETE /twin/memories/{id}` 及 `export_user_data` 只读导出钩子（V0.3，PR #65，`fd99aa4`，均已上线测试服；TWN-09 留待后续）
- 数据表：`twin_profile`（`018` 增 `last_daily_login_date`）、`twin_message`、`twin_memory`（`019`）、`notification_log`（`020`，DDL 见 `server/schema.sql`）
- 依赖：读 account 画像生成人格；向外暴露 `export_user_data(user_id)` 只读字典供 `account` ACC-08 导出使用。
- 开始写：实现步骤见 `code/README.md` 的 5 步；接口见 `contracts/api.md`。