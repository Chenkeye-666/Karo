# los 模块（Learning OS 总智能体 · V0.3 事件画像 + V1.0 决策闭环）

## 架构定位
- **轻量同库、零外部中间件**：不上 Kafka / Celery / Redis，全部事件、学情投影、决策规则与反哺信号落在同一关系库（MySQL 8 / SQLite 双兼容）。
- **单向投影与信号反哺铁律**：`los_profile` 仅从本人 `los_event` 事件流聚合生成并支持全量重放重建；决策通过 `los_signal` 与只读钩子 `get_active_signals_for_module()` 反哺业务端，**严禁反向直写 6 个业务模块库表**。
- **非阻断接入与规则护栏**：`record_event()` 通过 SAVEPOINT 隔离幂等写入；`LOS-04/07` AI 建议必须过规则/冷却/夜间静默/`crushed` 抑制护栏，LLM 异常自动降级纯规则。

## 端点（共 8 个：全部已实现，零遗留 501）
- `LOS-01` `POST /api/v1/los/events` — 幂等接入学习事件（已实现，新事件 201 / 重复 200）
- `LOS-02` `GET /api/v1/los/profile` — 只读查询 4 维统一学情画像投影（已实现）
- `LOS-02` `POST /api/v1/los/profile/rebuild` — 基于本人事件流重放重建画像（已实现）
- `LOS-03` `GET /api/v1/los/rules` — 查看内置 5 条决策规则字典（V1.0 已实现，冷启动幂等补种且不覆盖已有配置）
- `LOS-04/07` `POST /api/v1/los/decisions/evaluate` — 触发规则/AI 决策评估与频控过滤（V1.0 已实现，每日总上限 3 条/单规则冷却/22:30–07:30 夜间静默/`crushed` 抑制催学/AI 异常无感降级规则）
- `LOS-05` `GET /api/v1/los/signals` — 纯只读分页查询本人决策信号（V1.0 已实现，含等效过期态投射与跨模块只读钩子 `get_active_signals_for_module`）
- `LOS-06` `POST /api/v1/los/signals/{id}/feedback` — 提交采纳/忽略/完成反馈（V1.0 已实现，状态机防冲突 `409 LOS_SIGNAL_CONFLICT`）
- `LOS-06` `GET /api/v1/los/stats` — 查看窗口采纳率与闭环效果统计（V1.0 已实现，样本 `< 5` 标 `sufficient_sample=false`）

## 数据表（迁移 `028–032`）
- `los_event`：`UNIQUE uk_los_event_dedup (user_id, event_name, event_id)`、`KEY idx_los_event_user_time (user_id, occurred_at)`
- `los_profile`：`UNIQUE uk_los_profile_user (user_id)`
- `los_rule`：`UNIQUE uk_los_rule_code (code)`、`KEY idx_los_rule_enabled_priority (enabled, priority)`
- `los_signal`：`UNIQUE uk_los_signal_user_dedup (user_id, dedup_key)`、`KEY idx_los_signal_user_status`、`KEY idx_los_signal_user_target`
- `los_signal_feedback`：`UNIQUE uk_los_feedback_user_signal (user_id, signal_id)`、`KEY idx_los_feedback_user_time (user_id, created_at)`
