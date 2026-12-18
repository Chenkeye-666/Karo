# 数据库迁移

老库升级用 `code/server/scripts/migrate.py` 执行 `code/server/migrations/*.<方言>.sql`；由最新 `schema.sql` 建出的新库会自动创建 `schema_migration` 表并预置内置基线版本，之后新增迁移时可直接幂等运行 `scripts/migrate.py`。

## 规则

1. **一个迁移文件只放一条 DDL**：MySQL 的 DDL 隐式提交，同一文件里第二条若失败，第一条已生效但版本未登记，重跑会重复建列/索引导致报错。
2. **基线同步**：新增迁移并在 `schema.sql` 同步更新后，需在 `schema.sql` 末尾的 `INSERT IGNORE INTO schema_migration` 中登记该版本号；对由旧版 `schema.sql` 建出但尚无 `schema_migration` 记录的库，先执行 `--stamp <已含版本>` 再运行迁移。

## 用法

```bash
# 默认取 Config.SQLALCHEMY_DATABASE_URI，按方言执行
python scripts/migrate.py

# 指定数据库 / 预览
python scripts/migrate.py --db-url mysql+pymysql://user:pass@host/db
python scripts/migrate.py --dry-run

# 基线标记（不执行 DDL，仅登记 schema_migration）
python scripts/migrate.py --stamp head
python scripts/migrate.py --stamp 001_planned_sec
```

## 文件命名

`<序号>_<名称>.<方言>.sql`，如 `001_planned_sec.mysql.sql` / `001_planned_sec.sqlite.sql`；版本号即 `序号_名称`（≤64 字符），记录在 `schema_migration` 表。
