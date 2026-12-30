# brain — 智脑

负责人：B ｜ 分支：`backend-a` ｜ 接口：16 个（全部已实现并合入 `main`）

- 职责：文件上传与异步解析（统一 9 科字典、`pypdf` 真中文 PDF、450/80 语义重叠切片、复用 `ai_client.vision_extract` 图片 OCR）、Markdown 笔记（分页列表/详情/乐观锁编辑/软删）、学习日记、带引用流式资料问答（BM25+ Top-6 与零命中短路）、SM-2 间隔复习闪卡（`sm2.py`）。
- 功能：BRN-01/02/03/05（V0.1，PR #34/#36/#48）；BRN-01 真 PDF/重叠切片/图片 OCR 与 BRN-04 带引用流式 RAG（V0.2，PR #52）；BRN-02 笔记分页与 BRN-06 乐观锁编辑/软删联动解绑（V0.2，PR #53）；BRN-08 SM-2 闪卡 4 端点与 `export_user_data` 只读导出钩子（V0.3，PR #65，`fd99aa4`，均已上线测试服；BRN-07 留待后续）
- 数据表：`brain_file`（`015` 增 `deleted_at`）、`brain_note`（`016`/`017`）、`brain_diary`、`brain_chunk`、`brain_flashcard`（`026`，DDL 见 `server/schema.sql`）
- 依赖：依赖 `account/service.py` 鉴权、`app/common/subjects.py` 9 科字典与 `app/common/ai_client.py`；对外暴露 `get_linkable_resource` 供 `palace` 校验归属及 `export_user_data` 供 `account` ACC-08 只读导出；删除文件/笔记时同事务联动 `palace/service.py:unlink_by_resource`。
- 开始写：实现步骤见 `code/README.md` 的 5 步；接口见 `contracts/api.md`。