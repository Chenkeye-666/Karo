# 接口框架

> `account`（14 已实现）、`timer`（9 已实现）、`twin`（10 已实现）、`brain`（16 已实现）、`solve`（10 已实现）、`palace`（9 已实现）与 `los`（3 已实现，5 V1.0 骨架 501）共 **76** 个契约端点（**71 已实现 / 5 V1.0 501 占位**）。开发依据：`../功能实现规格书.md` 与 `../开发排期表.xlsx`。

## 目录

```
code/
├── contracts/api.md        76 端点契约（方法/路径/功能号/负责人/Sprint，V1.0 全员协议冻结）
├── server/
│   ├── schema.sql          29 张建模表（28 张业务表 + ai_daily_quota）+ schema_migration 运维表
│   ├── migrations/         双库增量迁移脚本 001–032（scripts/migrate.py 幂等执行）
│   ├── scripts/            migrate.py（双库迁移）+ purge_deleted_accounts.py（ACC-08 到期注销清理）
│   ├── app/__init__.py     应用工厂 + X-Client-Timezone 校验 + 微信 PATCH 转发白名单
│   ├── app/common/         信封 / 错误 / JWT / 流式 / AI 与视觉识图 / 内容安全底座 / 配额 / 存储 / 9 科字典
│   ├── app/modules/<m>/    routes(接口) schemas(入参) service(签名) repository(查询) models(模型)（7 模块含 los）
│   └── tests/              pytest 用例 491 条（契约/公共底座/7 模块业务/迁移/29 表结构一致性）
└── miniprogram/            小程序 7 页（V0.3 全量收官，128 条前端单测覆盖 71/71 已实现端点，估算主包 0.68 MB）
```

## 请求链路

```
时区校验（400）→ JWT 校验（401）→ routes._todo（501，带功能号）
实现后：routes(校验) → service(业务) → repository(带 user_id) → models → {data,meta} / {error,meta}
```

## 数据库

表结构以 `server/schema.sql` 为准；时间存 UTC（DATETIME(3)），自然日按 `X-Client-Timezone` 换算；查询必须带 `user_id`；跨模块不 JOIN 对方表。

## 实现一个端点（5 步）

1. 读规格书对应功能条目；
2. 写 `schemas.py` 入参校验（非法 422）；
3. 写 `service.py` 业务（替换 `raise NotImplementedError`）；
4. 写 `repository.py` 查询 + 按 schema.sql 建表；
5. 把 `routes.py` 的 `_todo(...)` 换成「校验 + service + success」，补 1 条 pytest。

## 命令

```bash
cd code/server && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cd code/server && .venv/bin/python -m pytest -q
cd code/server && .venv/bin/python run.py
```