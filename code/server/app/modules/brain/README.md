# brain — 智脑

负责人：B ｜ 分支：`backend-a` ｜ 接口：12 个（全部已实现并合入 `main`）

- 职责：文件上传与异步解析（统一 9 科字典、`pypdf` 真中文 PDF、450/80 语义重叠切片、复用 `ai_client.vision_extract` 图片 OCR）、Markdown 笔记（分页列表/详情/乐观锁编辑/软删）、学习日记、带引用流式资料问答（BM25+ Top-6 与零命中短路）。
- 功能：BRN-01/02/03/05（V0.1，PR #34/#36/#48）；BRN-01 真 PDF/重叠切片/图片 OCR 与 BRN-04 带引用流式 RAG（V0.2 W6，PR #52）；BRN-02 笔记分页与 BRN-06 乐观锁编辑/软删联动解绑（V0.2 W7，PR #53，均已合入 `main` 并上线测试服；BRN-07/08 留待后续）
- 数据表：`brain_file`（`015` 迁移增 `deleted_at`）、`brain_note`（`016`/`017` 迁移增 `deleted_at` 与 `idx_note_user_updated`）、`brain_diary`、`brain_chunk`（DDL 见 `server/schema.sql`）
- 依赖：依赖 `account/service.py` 鉴权、`app/common/subjects.py` 9 科字典与 `app/common/ai_client.py`；对外在 `brain/service.py` 暴露 `get_linkable_resource(user_id, resource_type, resource_id)`（纯 dict，自动过滤已软删记录）供 `palace`（`PLS-03/04`）校验归属；删除文件/笔记时通过延迟导入防御性调用 `palace/service.py:unlink_by_resource` 自动解绑。
- 开始写：实现步骤见 `code/README.md` 的 5 步；接口见 `contracts/api.md`。