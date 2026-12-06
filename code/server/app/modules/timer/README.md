# timer — 专注时钟

负责人：C ｜ 分支：栈式（pr/tmr-01 → pr/tmr-04 → pr/tmr-07 → pr/tmr-08a → pr/tmr-08b → pr/tmr-02，返修用 fix/w1-*） ｜ 接口：9 个（8 个已实现，TMR-05 interrupt 仍为 501）

- 职责：番茄/自由专注计时、暂停恢复、中断记录、完成结算、按客户端自然日连签、历史与统计。
- 功能：TMR-01/02/04/05/07/08（规格书 §2）
- 数据表：timer_session、timer_checkin（DDL 见 `server/schema.sql`）
- 依赖：依赖 account 的 JWT；行为数据本期只在模块内使用（跨模块聚合等 LOS）。
- 开始写：实现步骤见 `code/README.md` 的 5 步；接口见 `contracts/api.md`。