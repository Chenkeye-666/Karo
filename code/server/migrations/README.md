# 数据库迁移

老库升级用 `code/server/scripts/migrate.py` 执行 `code/server/migrations/*.<方言>.sql`；由最新 `schema.sql` 建出的新库会自动创建 `schema_migration` 表并预置内置基线版本，之后新增迁移时可直接幂等运行 `scripts/migrate.py`。

## 规则

1. **一个迁移文件只放一条 DDL**：MySQL 的 DDL 隐式提交，同一文件里第二条若失败，第一条已生效但版本未登记，重跑会重复建列/索引导致报错。
2. **基线同步**：新增迁移并在 `schema.sql` 同步更新后，需在 `schema.sql` 末尾的 `INSERT IGNORE INTO schema_migration` 中登记该版本号；对由旧版 `schema.sql` 建出但尚无 `schema_migration` 记录的库，先执行 `--stamp <已含版本>` 再运行迁移。
3. **双库并发与 SQLite 列修改约定**：MySQL 迁移执行时自动通过 `GET_LOCK` 互斥防多进程并发冲突；SQLite 不支持 `ALTER TABLE ... MODIFY COLUMN`（如改可空约束），应在 `scripts/migrate.py` 编写幂等前置钩子执行安全表重建并校验 `PRAGMA foreign_key_check == []`（参考 `012_user_phone_nullable`）。

## 已落地迁移清单（001–012）

- `001`–`009`（V0.1）：`planned_sec`、`twin_msg_user_id_idx`、`solve_needs_review`、`solve_updated_at`、`wrong_subject_tag`、`wrong_question_hash`、`wrong_subject_idx`、`wrong_hash_uk`（含前置非空回填与去重钩子）、`timer_status_end_idx`。
- `010_unify_subject_tag`（V0.2）：全站 4 表统一 9 科字典（`'高数' → '数学'`、空值/未知降级 `'未分类'`，含前置 `TRIM` 钩子）。
- `011_user_oauth`（V0.2）：新建第三方 OAuth 绑定表 `user_oauth`（`UNIQUE(provider, openid)`）。
- `012_user_phone_nullable`（V0.2）：`user_account.phone` 改可空支持个人主体微信登录（SQLite 走安全表重建钩子）。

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
