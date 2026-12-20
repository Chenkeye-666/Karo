# twin — 数字孪生（学伴）

负责人：B ｜ 分支：`backend-a` ｜ 接口：8 个（6 个已实现并合入 `main`；仅 V0.3 `TWN-04/06` 留待后续版本保持 501）

- 职责：形象选择、流式对话（情绪否定前缀防误标 + 近 10 轮上下文）、情绪感知与独立情绪状态查询、亲密度（含 `daily_login` 自然日单调递增幂等）、历史会话。
- 功能：TWN-02/03/05(对话)/07/08（V0.1，PR #32/#45）；V0.2 W7 已完成 `TWN-05 GET /twin/mood` 与 `TWN-07 daily_login` 每日幂等防刷（PR #53 已合入 `main` 并上线测试服；TWN-01 复用 ACC-04，TWN-04/06/09 留待 V0.3+）
- 数据表：`twin_profile`（`018` 迁移增 `last_daily_login_date`）、`twin_message`（DDL 见 `server/schema.sql`）
- 依赖：读 account 画像生成人格；后续 RAG 读 brain 资料。
- 开始写：实现步骤见 `code/README.md` 的 5 步；接口见 `contracts/api.md`。