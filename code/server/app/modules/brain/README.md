# brain — 智脑

负责人：B ｜ 分支：`backend-a` ｜ 接口：9 个（本期 7 个已实现；BRN-06 `PATCH /notes/{id}`、BRN-04 `POST /chat` 保持 501）

- 职责：文件上传与解析、Markdown 笔记、学习日记、文件筛选。
- 功能：BRN-01/02/03/05（规格书 §4；RAG/内容管理/图谱/卡片后续）
- 数据表：brain_file、brain_note、brain_diary、brain_chunk（DDL 见 `server/schema.sql`）
- 依赖：依赖 account（通过 `account/service.py` 只读校验）；对外在 `brain/service.py` 暴露 `get_linkable_resource(user_id, resource_type, resource_id)`（纯 dict）供 `palace`（`PLS-03/04`）校验归属与获取复习摘要。
- 开始写：实现步骤见 `code/README.md` 的 5 步；接口见 `contracts/api.md`。