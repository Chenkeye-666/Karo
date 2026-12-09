# timer — 专注时钟

负责人：C ｜ 分支：栈式（pr/tmr-01 → pr/tmr-04 → pr/tmr-07 → pr/tmr-08a → pr/tmr-08b → pr/tmr-02，返修用 fix/w1-*） ｜ 接口：9 个（8 个已实现，TMR-05 interrupt 仍为 501）

- 职责：番茄/自由专注计时、暂停恢复、中断记录、完成结算、按客户端自然日连签、历史与统计。
- 功能：TMR-01/02/04/05/07/08（规格书 §2）
- 数据表：timer_session、timer_checkin（DDL 见 `server/schema.sql`）
- 依赖：依赖 account 的 JWT；行为数据本期只在模块内使用（跨模块聚合等 LOS）。
- 开始写：实现步骤见 `code/README.md` 的 5 步；接口见 `contracts/api.md`。

## 前端待办（后端已就绪，页面本期未接入）

以下三项后端已实现，`code/miniprogram/pages/timer/index.js` 本期刻意未接入，不是漏实现：

- `GET /timer/sessions`（历史列表，`api.listSessions()`）：返回 `{ items, total }`，items 每项为完整 session，含 `elapsed_sec`
- `GET /timer/stats/month`（月度统计，`api.getMonthStats(month)`）：返回扁平对象 `month_duration_sec / session_count / valid_session_count / month_checkin_days`
- `PATCH /timer/sessions/{id}` 的 `heartbeat`（报活，`api.updateSession(id, 'heartbeat')`）：只允许 ongoing / paused，对已完成或已放弃会话返回 409 `SESSION_STATE_INVALID`

另外三条页面体验项由前端排期：

- 番茄时长选择器 5–120 分钟：后端 `planned_sec` 接受 300~7200 秒，页面现固定 1500，超出范围会 422
- 连续专注 ≥2 小时的休息提示：后端不设时长上限，`duration_sec` 如实返回，推荐前端跨阈值时只 setData 一次
- 本周专注展示未格式化：`stats.week_duration_sec` 是秒，建议统一用 `utils/format.js` 的 `formatDuration`

## 部署 / 迁移

- `planned_sec` 新增列的老库迁移：执行 `code/server/scripts/migrate.py`，规则见 `code/server/migrations/README.md`（新库无需迁移）。