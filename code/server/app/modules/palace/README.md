# palace — 记忆宫殿

负责人：C ｜ 分支：`backend-b` ｜ 接口：9 个（7 个已实现并合入 `main` PR #41/#46/#59；V0.2 `PLS-06/07` 2 个端点保持 501 待 W7 实现）

- 职责：房间初始化（幂等 + 默认 2 件物品）、物品摆放（20 件上限 + 曼哈顿距离自动避让 + 房间行锁防并发破上限）、链接/显式解绑笔记/文件/错题、跨模块源删除自动解绑、点击复习原子计数、重命名/移动/删除（奖励物品锁删）。
- 功能：PLS-01~05（V0.1 已完成）、`PLS-03` 显式解绑（`link_type="none"`）+ 跨模块 `unlink_by_resource` + `idx_item_user_link`（V0.2 W5 已合入 `main` PR #59，`45f0688`）；V0.2 W7 待落地 `PLS-06` 奖励发放（含满房 `pending_slot`）与 `PLS-07` 房间主题切换（`409 PALACE_THEME_LOCKED`）（PLS-08 离线同步后续）
- 数据表：`palace_room`、`palace_item`、`palace_skin`（V0.2 W7 新增 `palace_reward_log`，DDL 见 `server/schema.sql`，已全部接入表结构一致性测试）
- 依赖：所有 HTTP 入口先调 `account/service.py:ensure_active_user(user_id)`；链接内容通过 `brain/service.py:get_linkable_resource` 与 `solve/service.py:get_linkable_resource` 校验归属并取复习摘要，严禁跨模块 JOIN；已对外暴露 `unlink_by_resource(user_id, link_type, link_id)`（只做批量 UPDATE 不 commit，供 `brain`/`solve` 删除源资料时同事务自动解绑关联物品）。
- 开始写：实现步骤见 `code/README.md` 的 5 步；接口见 `contracts/api.md`。