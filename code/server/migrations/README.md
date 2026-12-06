# 数据库迁移

老库升级用 `code/server/scripts/migrate.py` 执行 `code/server/migrations/*.<方言>.sql`；新库直接由 `schema.sql`（或 `db.create_all()`）建出，**不需要跑迁移**。

## 规则

1. **一个迁移文件只放一条 DDL**：MySQL 的 DDL 隐式提交，同一文件里第二条若失败，第一条已生效但版本未登记，重跑会重复建列/索引导致报错。
2. **新库不跑迁移**：`schema.sql` / `create_all` 已包含最新列，迁移只为老库补历史差异；新库跑迁移会重复建列。

## 用法

```bash
# 默认取 Config.SQLALCHEMY_DATABASE_URI，按方言执行
python scripts/migrate.py

# 指定数据库 / 预览
python scripts/migrate.py --db-url mysql+pymysql://user:pass@host/db
python scripts/migrate.py --dry-run
```

## 文件命名

`<序号>_<名称>.<方言>.sql`，如 `001_planned_sec.mysql.sql` / `001_planned_sec.sqlite.sql`；版本号即 `序号_名称`，记录在 `schema_migration` 表。
