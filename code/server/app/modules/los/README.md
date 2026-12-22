# los 模块（Learning OS 总智能体 · V0.3 轻量同库骨架）

## 架构定位
- **轻量同库、零外部中间件**：不上 Kafka / Celery / Redis，全部事件与学情投影落在同一关系库（MySQL 8 / SQLite 双兼容）。
- **单向投影铁律**：`los_profile` 仅从本人 `los_event` 事件流聚合生成并支持全量重放重建，**严禁反向直写 6 个业务模块库表**。
- **非阻断接入**：`los/service.py:record_event()` 通过 SAVEPOINT 隔离幂等写入（`UNIQUE(user_id, event_name, event_id)`），任何冲突或异常均不反向回滚主业务事务。

## 端点（当前 V0.3 骨架均返回 501 占位）
- `LOS-01` `POST /api/v1/los/events` — 幂等接入学习事件
- `LOS-02` `GET /api/v1/los/profile` — 读取统一学情画像投影
- `LOS-02` `POST /api/v1/los/profile/rebuild` — 基于事件流重放重建画像

## 数据表（迁移 `032` / `033`）
- `los_event`：`UNIQUE uk_los_event_dedup (user_id, event_name, event_id)`、`KEY idx_los_event_user_time (user_id, occurred_at)`
- `los_profile`：`UNIQUE uk_los_profile_user (user_id)`
