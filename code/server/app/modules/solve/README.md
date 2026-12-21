# solve — AI 解题室

负责人：C ｜ 分支：`backend-b` ｜ 接口：10 个（7 个已实现并合入 `main` PR #37/#46/#48；`SLV-06` 待 V0.2 W5、`SLV-07` 待 V0.2 W6、`SLV-08` 留待 V0.3，均保持 501）

- 职责：拍照 OCR（V0.1 占位识题，V0.2 W6 接入公共 `ai_client.vision_extract` 真实视觉大模型 OCR + 同图缓存）、手动录入、AI 流式求解与结构化结果回读、一键错题（归一化 hash 去重）、错题本筛选与状态管理（已接入统一 9 科字典）。
- 功能：SLV-01(占位)/02/03/04/05（V0.1 已完成）；V0.2 W5–W7 落地 SLV-06 解题历史分页、SLV-05 错题分页与删除联动宫殿解绑、SLV-01 真 OCR、SLV-07 3 层引导式求解（SLV-08 变式题留待 V0.3）
- 数据表：`solve_session`、`wrong_question`（V0.2 W6 新增 `solve_ocr_record`，DDL 见 `server/schema.sql`，已接入表结构一致性测试）
- 依赖：依赖 `account/service.py:ensure_active_user` 鉴权与 `app/common/subjects.py` 9 科字典；对外在 `solve/service.py` 暴露 `get_linkable_resource(user_id, resource_type, resource_id)`（纯 dict，支持 `wrong`）供 `palace`（`PLS-03/04`）校验归属；V0.2 W7 删除错题时将调用 `palace/service.py:unlink_by_resource` 自动解绑。
- 开始写：实现步骤见 `code/README.md` 的 5 步；接口见 `contracts/api.md`。