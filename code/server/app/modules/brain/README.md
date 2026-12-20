# brain — 智脑

负责人：B ｜ 分支：`backend-a` ｜ 接口：12 个（7 个已实现；5 个 V0.2 端点 `GET /brain/notes`、`PATCH /brain/notes/{id}`、`DELETE /brain/files/{id}`、`DELETE /brain/notes/{id}`、`POST /brain/chat` 保持 501 待 W6–W7 实现）

- 职责：文件上传与异步解析（已接入统一 9 科字典）、Markdown 笔记、学习日记、文件筛选；V0.2 补齐真 PDF/图片 OCR、带引用流式 RAG、云端笔记分页、乐观锁编辑与软删联动宫殿解绑。
- 功能：BRN-01/02(创建与详情)/03/05（V0.1 已完成，PR #34/#36/#48）；V0.2 W6–W7 落地 BRN-01 真 PDF/图片 OCR、BRN-04 资料问答、BRN-02 分页列表与 BRN-06 编辑/软删（BRN-07/08 后续）
- 数据表：`brain_file`、`brain_note`、`brain_diary`、`brain_chunk`（DDL 见 `server/schema.sql`）
- 依赖：依赖 `account/service.py` 鉴权与 `app/common/subjects.py` 9 科字典；对外在 `brain/service.py` 暴露 `get_linkable_resource(user_id, resource_type, resource_id)`（纯 dict）供 `palace`（`PLS-03/04`）校验归属；V0.2 W7 软删文件/笔记时将调用 `palace/service.py:unlink_by_resource` 自动解绑。
- 开始写：实现步骤见 `code/README.md` 的 5 步；接口见 `contracts/api.md`。