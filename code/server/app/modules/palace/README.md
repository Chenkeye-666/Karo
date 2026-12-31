# palace — 记忆宫殿

负责人：C ｜ 分支：`backend-b` ｜ 接口：9 个（9/9 全部实现并合入 `main` PR #41/#46/#59/#62，V0.2 全部收官）

- 职责：房间初始化（幂等 + 默认 2 件物品 + 同级下发主题解锁状态）、物品摆放（20 件上限 + 曼哈顿距离自动避让 + 房间行锁防并发破上限）、链接/显式解绑笔记/文件/错题、跨模块源删除自动解绑、点击复习原子计数、重命名/移动/删除（奖励物品锁删）、5 项单调成就奖励发放（满房 `pending_slot` 自动补发）与 3 套主题切换（`library`/`forest`/`ocean`）。
- 功能：PLS-01~05（V0.1 + V0.2 W5 显式解绑/`unlink_by_resource` PR #59，`45f0688`）与 PLS-06 成就奖励发放、PLS-07 房间主题切换（PR #62，`9db3367`）已全部合入并上线测试服（PLS-08 离线同步留待后续）
- 数据表：`palace_room`、`palace_item`、`palace_skin`、`palace_reward_log`（DDL 见 `server/schema.sql`，已全部接入 26 表结构一致性测试）
- 依赖：所有 HTTP 入口先调 `account/service.py:ensure_active_user(user_id)`；链接内容通过 `brain/service.py:get_linkable_resource` 与 `solve/service.py:get_linkable_resource` 校验归属并取复习摘要，成就指标只读调用 `timer/service.py:get_readonly_focus_stats` 与 `brain/service.py:list_files`，严禁跨模块 JOIN；对外暴露 `unlink_by_resource(user_id, link_type, link_id)`（只做批量 UPDATE 不 commit，供 `brain`/`solve` 删除源资料时同事务自动解绑关联物品）与只读导出钩子 `export_user_data(user_id)`（PR #67 `dec4a7c`，供 `account` `ACC-08`，不建房不发奖零写副作用）。
- 开始写：实现步骤见 `code/README.md` 的 5 步；接口见 `contracts/api.md`。