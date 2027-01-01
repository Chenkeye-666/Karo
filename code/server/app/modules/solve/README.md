# solve — AI 解题室

负责人：C ｜ 分支：`backend-b` ｜ 接口：10 个（10/10 全部已实现并合入 `main` PR #37/#46/#48/#59/#62/#67，V0.3 全收官）

- 职责：拍照 OCR（已接入公共 `ai_client.vision_extract` 真实视觉大模型 + `solve_ocr_record` 同图缓存与并发/孤儿图防护）、手动录入、AI 流式求解与结构化结果回读、3 层引导式提示（`SLV-07` 缓存 + `hinting` 草稿隔离）、变式题实时推荐（`SLV-08` 归属先于配额 + 围栏正则优先解析）、解题历史分页、一键错题（归一化 hash 去重）、错题本筛选分页与删除联动宫殿解绑（已接入统一 9 科字典）。
- 功能：SLV-01(真 OCR+缓存)/02/03/04/05(含分页与删错题联动解绑)/06(解题历史分页)/07(3 层引导提示)/08(变式题推荐) 全部完成并上线测试服（PR #59 `45f0688` + PR #62 `9db3367` + PR #67 `dec4a7c`）
- 数据表：`solve_session`（含 `hints` 列）、`wrong_question`、`solve_ocr_record`（DDL 见 `server/schema.sql`，已全部接入 26 表结构一致性测试）
- 依赖：依赖 `account/service.py:ensure_active_user` 鉴权与 `app/common/subjects.py` 9 科字典；对外在 `solve/service.py` 暴露 `get_linkable_resource(user_id, resource_type, resource_id)`（纯 dict，支持 `wrong`）供 `palace`（`PLS-03/04`）校验归属，以及 `export_user_data(user_id)` 只读导出钩子（仅导 `solved` 会话、错题与 OCR 记录，剔除 `hinting` 草稿）供 `account` `ACC-08` 调用；删除错题时同事务调用 `palace/service.py:unlink_by_resource` 自动解绑。
- 开始写：实现步骤见 `code/README.md` 的 5 步；接口见 `contracts/api.md`。