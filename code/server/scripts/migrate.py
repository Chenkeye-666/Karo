"""数据库迁移脚本：直连数据库，按方言顺序执行 code/server/migrations/*.<方言>.sql。

用法：
    python scripts/migrate.py                      # 默认取 Config.SQLALCHEMY_DATABASE_URI
    python scripts/migrate.py --db-url <uri>       # 指定数据库
    python scripts/migrate.py --dry-run            # 只打印待执行迁移，不执行
    python scripts/migrate.py --stamp head         # 将全部迁移标记为已应用（不执行 DDL，用于新库或历史基线对齐）
    python scripts/migrate.py --stamp 001_planned_sec  # 将指定版本及之前迁移标记为已应用

约定：
    - 版本表 schema_migration(version PK, applied_at DATETIME(3))，applied_at 存 UTC。
    - 迁移文件命名 <序号>_<名称>.<方言>.sql，版本号 = 序号_名称，一个文件只放一条 DDL。
"""

import argparse
from datetime import datetime, timezone
from pathlib import Path
import re
import sys

from sqlalchemy import create_engine, inspect, text

SERVER_DIR = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = SERVER_DIR / "migrations"
MAX_VERSION_LEN = 64


def _detect_dialect(db_url):
    """uri 以 mysql 开头→mysql，sqlite→sqlite，否则报错。"""
    if db_url.startswith("mysql"):
        return "mysql"
    if db_url.startswith("sqlite"):
        return "sqlite"
    raise ValueError(f"不支持的数据库方言：{db_url}")


def _default_db_url():
    """默认 URI 取 Config；Windows 下 sqlite 路径反斜杠转 posix。"""
    sys.path.insert(0, str(SERVER_DIR))
    from app.config import Config  # 延迟 import：避免 import scripts.migrate 时加载整个 app

    url = Config.SQLALCHEMY_DATABASE_URI
    if url.startswith("sqlite:///"):
        path = url[len("sqlite:///") :]
        if "\\" in path:
            url = "sqlite:///" + Path(path).as_posix()
    return url


def _utc_now_str():
    """格式化 UTC DATETIME(3) 字符串，避免 Python 3.12 sqlite3 默认 datetime adapter 弃用告警。"""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def _ensure_version_table(engine, dialect):
    ddl = (
        "CREATE TABLE IF NOT EXISTS schema_migration ("
        "version VARCHAR(64) NOT NULL PRIMARY KEY, "
        "applied_at DATETIME(3) NOT NULL"
        ")"
    )
    if dialect == "mysql":
        ddl += " ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
    with engine.begin() as conn:
        conn.exec_driver_sql(ddl)


def _applied_versions(engine):
    if "schema_migration" not in inspect(engine).get_table_names():
        return set()
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT version FROM schema_migration")).fetchall()
    return {row[0] for row in rows}


def _version_sort_key(version):
    m = re.match(r"^(\d+)", version)
    return (int(m.group(1)), version) if m else (10**9, version)


def _migration_files(dialect):
    """按数字序号排序，只取匹配方言；version = 去掉 .<方言>.sql 后缀。"""
    suffix = f".{dialect}.sql"
    items = [(path.name[: -len(suffix)], path) for path in MIGRATIONS_DIR.glob(f"*{suffix}")]
    items.sort(key=lambda item: _version_sort_key(item[0]))
    for version, path in items:
        if len(version) > MAX_VERSION_LEN:
            raise ValueError(f"迁移版本号超过 {MAX_VERSION_LEN} 字符：{path.name}")
    return items


def stamp_migrations(db_url, target="head"):
    """仅登记 schema_migration 基线版本而不执行 DDL，返回新登记的版本数。"""
    dialect = _detect_dialect(db_url)
    migrations = _migration_files(dialect)
    all_versions = [v for v, _ in migrations]
    if target == "head":
        to_stamp = all_versions
    else:
        if target not in all_versions:
            raise ValueError(f"未找到目标迁移版本：{target}")
        idx = all_versions.index(target)
        to_stamp = all_versions[: idx + 1]

    engine = create_engine(db_url)
    try:
        _ensure_version_table(engine, dialect)
        applied_versions = _applied_versions(engine)
        stamped = 0
        now_str = _utc_now_str()
        with engine.begin() as conn:
            for version in to_stamp:
                if version in applied_versions:
                    continue
                conn.execute(
                    text("INSERT INTO schema_migration (version, applied_at) VALUES (:v, :t)"),
                    {"v": version, "t": now_str},
                )
                print(f"标记基线 {version}")
                stamped += 1
        if stamped == 0:
            print("基线版本均已登记")
        return stamped
    finally:
        engine.dispose()


def run_migrations(db_url, dry_run=False):
    """执行待应用迁移，返回 (applied, skipped)。

    dry_run 不执行任何 DDL（连版本表都不建），只打印待执行项，返回 (0, 已应用数)。
    """
    dialect = _detect_dialect(db_url)
    migrations = _migration_files(dialect)
    engine = create_engine(db_url)
    try:
        if dry_run:
            applied_versions = _applied_versions(engine)
            pending = [v for v, _ in migrations if v not in applied_versions]
            for v in pending:
                print(f"将执行 {v}")
            return 0, len(applied_versions)

        _ensure_version_table(engine, dialect)
        applied_versions = _applied_versions(engine)

        applied = 0
        skipped = 0
        for version, path in migrations:
            if version in applied_versions:
                print(f"跳过 {version}（已应用）")
                skipped += 1
                continue
            sql = path.read_text(encoding="utf-8").strip()
            if not sql:
                continue
            try:
                with engine.begin() as conn:
                    conn.exec_driver_sql(sql)
                    conn.execute(
                        text("INSERT INTO schema_migration (version, applied_at) VALUES (:v, :t)"),
                        {"v": version, "t": _utc_now_str()},
                    )
            except Exception as e:
                # MySQL DDL 隐式提交，失败后无法回滚；只登记成功的版本，此处直接停。
                raise RuntimeError(f"迁移失败：{path.name}") from e
            print(f"应用 {version}")
            applied += 1

        if applied == 0:
            print("无待执行迁移")
        else:
            print(f"应用 {applied} 个、跳过 {skipped} 个")
        return applied, skipped
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description="数据库迁移")
    parser.add_argument("--db-url", default=None, help="数据库 URI，缺省取 Config.SQLALCHEMY_DATABASE_URI")
    parser.add_argument("--dry-run", action="store_true", help="只打印待执行迁移，不执行 DDL")
    parser.add_argument("--stamp", default=None, help="仅标记基线版本而不执行 DDL（支持 head 或具体版本号）")
    args = parser.parse_args()
    try:
        db_url = args.db_url or _default_db_url()
        if args.stamp:
            stamp_migrations(db_url, target=args.stamp)
        else:
            run_migrations(db_url, dry_run=args.dry_run)
    except (RuntimeError, ValueError) as e:
        print(e, file=sys.stderr)
        if e.__cause__ is not None:
            print(e.__cause__, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
