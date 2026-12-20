# twin — 数字孪生（学伴）

负责人：B ｜ 分支：`backend-a` ｜ 接口：8 个（5 个已实现；`TWN-05 GET /twin/mood` 待 V0.2 W7，`TWN-04/06` 留待 V0.3，均按契约保持 501）

- 职责：形象选择、流式对话（情绪否定前缀防误标 + 近 10 轮上下文）、情绪语气、亲密度、历史会话。
- 功能：TWN-02/03/05(对话)/07/08（V0.1 已完成，PR #32/#45）；V0.2 W7 补齐 `GET /twin/mood` 与亲密度每日幂等防刷（TWN-01 复用 ACC-04，TWN-04/06/09 后续）
- 数据表：twin_profile、twin_message（DDL 见 `server/schema.sql`）
- 依赖：读 account 画像生成人格；后续 RAG 读 brain 资料。
- 开始写：实现步骤见 `code/README.md` 的 5 步；接口见 `contracts/api.md`。