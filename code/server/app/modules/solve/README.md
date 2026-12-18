# solve — AI 解题室

负责人：C ｜ 分支：`backend-b` ｜ 接口：10 个（本期 7 个已实现并合入 `main` PR #37；`SLV-06/07/08` 3 个后续端点保持 501）

- 职责：拍照 OCR（当前默认 `mock` 占位，预留 `OCR_PROVIDER` 扩展）、手动录入、AI 流式求解与结构化结果回读、一键错题（去重）、错题本筛选与状态管理。
- 功能：SLV-01/02/03/04/05（规格书 §5，已合入 `main`；历史/引导/变式后续）
- 数据表：solve_session、wrong_question（DDL 见 `server/schema.sql`，已接入表结构一致性测试）
- 依赖：依赖 `account/service.py:ensure_active_user` 鉴权；对外在 `solve/service.py` 暴露 `get_linkable_resource(user_id, resource_type, resource_id)`（纯 dict，支持 `wrong`）供 `palace`（`PLS-03/04`）校验归属与获取复习摘要。
- 开始写：实现步骤见 `code/README.md` 的 5 步；接口见 `contracts/api.md`。