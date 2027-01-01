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
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import re
import sys

from sqlalchemy import create_engine, inspect, text

SERVER_DIR = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = SERVER_DIR / "migrations"
MAX_VERSION_LEN = 64
MYSQL_MIGRATION_LOCK = "karo_schema_migration"
MYSQL_MIGRATION_LOCK_TIMEOUT = 30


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


def _compute_wrong_question_hash(raw_text: str) -> str:
    """与 solve.service.question_hash 对齐的轻量纯标准库指纹，供 008 唯一索引前安全回填存量行。"""
    chars = []
    for ch in raw_text or "":
        if ch == "\u3000":
            chars.append(" ")
        elif "\uff01" <= ch <= "\uff5e":
            chars.append(chr(ord(ch) - 0xFEE0))
        else:
            chars.append(ch)
    normalized = re.sub(r"\s+", "", "".join(chars))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _backfill_wrong_question_hash(conn) -> int:
    """在 008_wrong_hash_uk 建唯一索引前，为存量 question_hash='' 的错题回填 64 位 SHA-256 指纹。

    若历史库中同一用户已存在重复题干，为后续重复行生成确定性防冲突指纹（不删数据），
    保证 CREATE UNIQUE INDEX uk_wrong_user_hash 绝不会因 Duplicate entry 中断升级。
    """
    rows = conn.execute(
        text("SELECT id, user_id, question_text, question_hash FROM wrong_question ORDER BY id ASC")
    ).fetchall()
    if not rows:
        return 0

    seen = {(int(r[1]), r[3]) for r in rows if r[3]}
    updated = 0
    for row_id, user_id, question_text, current_hash in rows:
        if current_hash:
            continue
        uid = int(user_id)
        h = _compute_wrong_question_hash(question_text or "")
        if (uid, h) in seen:
            h = hashlib.sha256(f"{h}:dup:{row_id}".encode("utf-8")).hexdigest()
        seen.add((uid, h))
        conn.execute(
            text("UPDATE wrong_question SET question_hash = :h WHERE id = :id"),
            {"h": h, "id": row_id},
        )
        updated += 1
    return updated


def _unify_subject_tags(conn) -> int:
    """在 010_unify_subject_tag 迁移前，将存量 4 表的历史「高数」归并为「数学」、空白归并为「未分类」，并修剪 9 科标准值首尾空格。"""
    inspector = inspect(conn)
    existing_tables = set(inspector.get_table_names())
    updated = 0
    for table in ("timer_session", "brain_file", "solve_session", "wrong_question"):
        if table not in existing_tables:
            continue
        cols = {col["name"] for col in inspector.get_columns(table)}
        if "subject_tag" not in cols:
            continue
        r1 = conn.execute(text(f"UPDATE {table} SET subject_tag = '数学' WHERE TRIM(subject_tag) = '高数'"))
        r2 = conn.execute(text(f"UPDATE {table} SET subject_tag = '未分类' WHERE TRIM(subject_tag) = ''"))
        r3 = conn.execute(
            text(
                f"UPDATE {table} SET subject_tag = TRIM(subject_tag) "
                "WHERE LENGTH(subject_tag) != LENGTH(TRIM(subject_tag)) "
                "AND TRIM(subject_tag) IN ('未分类', '数学', '英语', '政治', '专业课', '物理', '化学', '编程', '其他')"
            )
        )
        updated += (r1.rowcount or 0) + (r2.rowcount or 0) + (r3.rowcount or 0)
    return updated


def _rebuild_sqlite_user_account_nullable_phone(conn) -> int:
    """SQLite 不支持 MODIFY COLUMN：在 012 迁移前安全重建 user_account，令 phone 允许 NULL 且保留唯一约束与存量数据。"""
    if conn.dialect.name != "sqlite":
        return 0
    inspector = inspect(conn)
    if "user_account" not in set(inspector.get_table_names()):
        return 0
    rows = conn.execute(text("PRAGMA table_info(user_account)")).fetchall()
    phone_col = next((r for r in rows if r[1] == "phone"), None)
    if phone_col is None or int(phone_col[3]) == 0:
        return 0

    existing_cols = [r[1] for r in rows]
    standard_cols = (
        "id",
        "phone",
        "nickname",
        "avatar_url",
        "grade",
        "major",
        "goal",
        "status",
        "last_login_at",
        "created_at",
        "updated_at",
    )
    copy_cols = [c for c in standard_cols if c in existing_cols]
    col_sql = ", ".join(copy_cols)

    conn.exec_driver_sql("DROP TABLE IF EXISTS user_account__new")
    conn.exec_driver_sql(
        "CREATE TABLE user_account__new ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "phone VARCHAR(20) NULL, "
        "nickname VARCHAR(20) NOT NULL DEFAULT '', "
        "avatar_url VARCHAR(255) NOT NULL DEFAULT '', "
        "grade VARCHAR(16) NOT NULL DEFAULT '', "
        "major VARCHAR(32) NOT NULL DEFAULT '', "
        "goal VARCHAR(128) NOT NULL DEFAULT '', "
        "status VARCHAR(16) NOT NULL DEFAULT 'active', "
        "last_login_at DATETIME NULL, "
        "created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, "
        "updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP"
        ")"
    )
    conn.exec_driver_sql(f"INSERT INTO user_account__new ({col_sql}) SELECT {col_sql} FROM user_account")
    conn.exec_driver_sql("DROP TABLE user_account")
    conn.exec_driver_sql("ALTER TABLE user_account__new RENAME TO user_account")
    conn.exec_driver_sql("CREATE UNIQUE INDEX IF NOT EXISTS uk_user_phone ON user_account (phone)")
    conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS idx_user_status ON user_account (status)")
    return 1


def _rebuild_sqlite_solve_session_model_width(conn) -> int:
    """SQLite 不支持 MODIFY COLUMN：在 022 迁移前安全重建 solve_session，令 model 放宽到 VARCHAR(64)。

    保留 wrong_question.session_id 对该表的外键引用（by name，重建后表名不变）与存量数据；
    重建后校验 PRAGMA foreign_key_check 必须为空。幂等：model 已是 64 宽则直接返回 0。
    """
    if conn.dialect.name != "sqlite":
        return 0
    inspector = inspect(conn)
    if "solve_session" not in set(inspector.get_table_names()):
        return 0
    rows = conn.execute(text("PRAGMA table_info(solve_session)")).fetchall()
    model_col = next((r for r in rows if r[1] == "model"), None)
    if model_col is None or "64" in str(model_col[2]).upper():
        return 0

    existing_cols = [r[1] for r in rows]
    standard_cols = (
        "id", "user_id", "subject_tag", "source", "question_text", "image_url",
        "solution_steps", "final_answer", "knowledge_tags", "needs_review",
        "model", "status", "created_at", "updated_at",
    )
    copy_cols = [c for c in standard_cols if c in existing_cols]
    col_sql = ", ".join(copy_cols)

    conn.exec_driver_sql("DROP TABLE IF EXISTS solve_session__new")
    conn.exec_driver_sql(
        "CREATE TABLE solve_session__new ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "user_id INTEGER NOT NULL, "
        "subject_tag VARCHAR(32) NOT NULL DEFAULT '未分类', "
        "source VARCHAR(16) NOT NULL DEFAULT 'manual', "
        "question_text TEXT NOT NULL, "
        "image_url VARCHAR(255) NOT NULL DEFAULT '', "
        "solution_steps TEXT NULL, "
        "final_answer TEXT NULL, "
        "knowledge_tags TEXT NULL, "
        "needs_review BOOLEAN NOT NULL DEFAULT 0, "
        "model VARCHAR(64) NOT NULL DEFAULT '', "
        "status VARCHAR(16) NOT NULL DEFAULT 'solving', "
        "created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, "
        "updated_at DATETIME NULL, "
        "CONSTRAINT fk_solve_user FOREIGN KEY (user_id) REFERENCES user_account (id)"
        ")"
    )
    conn.exec_driver_sql(f"INSERT INTO solve_session__new ({col_sql}) SELECT {col_sql} FROM solve_session")
    conn.exec_driver_sql("DROP TABLE solve_session")
    conn.exec_driver_sql("ALTER TABLE solve_session__new RENAME TO solve_session")
    conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS idx_solve_user_time ON solve_session (user_id, created_at)")
    violations = conn.execute(text("PRAGMA foreign_key_check")).fetchall()
    if violations:
        raise RuntimeError(f"solve_session 表重建后外键检查失败：{violations}")
    fk_rows = conn.execute(text("PRAGMA foreign_key_list(solve_session)")).fetchall()
    if not any(r[2] == "user_account" and r[3] == "user_id" and r[4] == "id" for r in fk_rows):
        raise RuntimeError("solve_session 重建后缺少 user_id -> user_account(id) 外键")
    return 1


def _rebuild_sqlite_timer_session_add_user_fk(conn) -> int:
    """SQLite 不支持 ALTER TABLE ADD CONSTRAINT：在 033 迁移前安全重建 timer_session，补 fk_session_user 外键并保留存量数据。

    幂等：foreign_key_list 已含 fk_session_user 则直接返回 0。
    """
    if conn.dialect.name != "sqlite":
        return 0
    inspector = inspect(conn)
    if "timer_session" not in set(inspector.get_table_names()):
        return 0
    fk_rows = conn.execute(text("PRAGMA foreign_key_list(timer_session)")).fetchall()
    if any(r[2] == "user_account" and r[3] == "user_id" and r[4] == "id" for r in fk_rows):
        return 0

    rows = conn.execute(text("PRAGMA table_info(timer_session)")).fetchall()
    existing_cols = [r[1] for r in rows]
    standard_cols = (
        "id", "user_id", "mode", "planned_sec", "subject_tag", "status",
        "start_at", "end_at", "target_end_at", "paused_at", "paused_sec",
        "duration_sec", "interrupted", "cutoff_by_max_duration", "interrupt_count",
        "created_at", "updated_at",
    )
    copy_cols = [c for c in standard_cols if c in existing_cols]
    col_sql = ", ".join(copy_cols)

    conn.exec_driver_sql("DROP TABLE IF EXISTS timer_session__new")
    conn.exec_driver_sql(
        "CREATE TABLE timer_session__new ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "user_id INTEGER NOT NULL, "
        "mode VARCHAR(16) NOT NULL DEFAULT 'pomodoro', "
        "planned_sec INTEGER NULL, "
        "subject_tag VARCHAR(32) NOT NULL DEFAULT '未分类', "
        "status VARCHAR(16) NOT NULL DEFAULT 'ongoing', "
        "start_at DATETIME NOT NULL, "
        "end_at DATETIME NULL, "
        "target_end_at DATETIME NULL, "
        "paused_at DATETIME NULL, "
        "paused_sec INTEGER NOT NULL DEFAULT 0, "
        "duration_sec INTEGER NULL, "
        "interrupted BOOLEAN NOT NULL DEFAULT 0, "
        "cutoff_by_max_duration BOOLEAN NOT NULL DEFAULT 0, "
        "interrupt_count INTEGER NOT NULL DEFAULT 0, "
        "created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, "
        "updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, "
        "CONSTRAINT fk_session_user FOREIGN KEY (user_id) REFERENCES user_account (id)"
        ")"
    )
    conn.exec_driver_sql(f"INSERT INTO timer_session__new ({col_sql}) SELECT {col_sql} FROM timer_session")
    conn.exec_driver_sql("DROP TABLE timer_session")
    conn.exec_driver_sql("ALTER TABLE timer_session__new RENAME TO timer_session")
    conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS idx_session_user_status ON timer_session (user_id, status)")
    conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS idx_session_user_start ON timer_session (user_id, start_at)")
    conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS idx_session_user_status_end ON timer_session (user_id, status, end_at)")
    violations = conn.execute(text("PRAGMA foreign_key_check")).fetchall()
    if violations:
        raise RuntimeError(f"timer_session 表重建后外键检查失败：{violations}")
    fk_rows = conn.execute(text("PRAGMA foreign_key_list(timer_session)")).fetchall()
    if not any(r[2] == "user_account" and r[3] == "user_id" and r[4] == "id" for r in fk_rows):
        raise RuntimeError("timer_session 重建后缺少 user_id -> user_account(id) 外键")
    return 1


def _rebuild_sqlite_timer_checkin_add_user_fk(conn) -> int:
    """SQLite 不支持 ALTER TABLE ADD CONSTRAINT：在 034 迁移前补 fk_checkin_user 外键。

    三态：表不存在 → 建空表（7 列 + fk_checkin_user，不加表内 UNIQUE，唯一约束由命名索引 uk_checkin_user_date 承担）；
    表存在且已含外键 → 返回 0（幂等）；表存在但无外键 → 安全重建并保留存量数据。
    """
    if conn.dialect.name != "sqlite":
        return 0
    inspector = inspect(conn)
    table_exists = "timer_checkin" in set(inspector.get_table_names())

    if table_exists:
        fk_rows = conn.execute(text("PRAGMA foreign_key_list(timer_checkin)")).fetchall()
        if any(r[2] == "user_account" and r[3] == "user_id" and r[4] == "id" for r in fk_rows):
            return 0  # 已含外键
        rows = conn.execute(text("PRAGMA table_info(timer_checkin)")).fetchall()
        existing_cols = [r[1] for r in rows]
        standard_cols = ("id", "user_id", "checkin_date", "streak", "total_days", "created_at", "updated_at")
        copy_cols = [c for c in standard_cols if c in existing_cols]
    else:
        copy_cols = []

    conn.exec_driver_sql("DROP TABLE IF EXISTS timer_checkin__new")
    conn.exec_driver_sql(
        "CREATE TABLE timer_checkin__new ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "user_id INTEGER NOT NULL, "
        "checkin_date DATE NOT NULL, "
        "streak INTEGER NOT NULL DEFAULT 1, "
        "total_days INTEGER NOT NULL DEFAULT 1, "
        "created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, "
        "updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, "
        "CONSTRAINT fk_checkin_user FOREIGN KEY (user_id) REFERENCES user_account (id)"
        ")"
    )
    if copy_cols:
        col_sql = ", ".join(copy_cols)
        conn.exec_driver_sql(f"INSERT INTO timer_checkin__new ({col_sql}) SELECT {col_sql} FROM timer_checkin")
    if table_exists:
        conn.exec_driver_sql("DROP TABLE timer_checkin")
    conn.exec_driver_sql("ALTER TABLE timer_checkin__new RENAME TO timer_checkin")
    conn.exec_driver_sql("CREATE UNIQUE INDEX IF NOT EXISTS uk_checkin_user_date ON timer_checkin (user_id, checkin_date)")
    violations = conn.execute(text("PRAGMA foreign_key_check")).fetchall()
    if violations:
        raise RuntimeError(f"timer_checkin 表重建后外键检查失败：{violations}")
    fk_rows = conn.execute(text("PRAGMA foreign_key_list(timer_checkin)")).fetchall()
    if not any(r[2] == "user_account" and r[3] == "user_id" and r[4] == "id" for r in fk_rows):
        raise RuntimeError("timer_checkin 重建后缺少 user_id -> user_account(id) 外键")
    return 1


def _add_mysql_timer_session_user_fk(conn) -> int:
    """MySQL 侧给 timer_session 补 fk_session_user 外键（三态：缺表跳过 / 有表无外键 ALTER / 已有外键跳过）。"""
    if conn.dialect.name != "mysql":
        return 0
    inspector = inspect(conn)
    if "timer_session" not in set(inspector.get_table_names()):
        return 0
    for fk in inspector.get_foreign_keys("timer_session"):
        if fk["constrained_columns"] == ["user_id"] and fk["referred_table"] == "user_account" and fk["referred_columns"] == ["id"]:
            return 0  # 已有等价外键
    conn.exec_driver_sql("ALTER TABLE timer_session ADD CONSTRAINT fk_session_user FOREIGN KEY (user_id) REFERENCES user_account (id)")
    return 1


def _add_mysql_timer_checkin_user_fk(conn) -> int:
    """MySQL 侧给 timer_checkin 补 fk_checkin_user 外键（三态：缺表跳过交给迁移文件 / 有表无外键 ALTER / 已有外键跳过）。"""
    if conn.dialect.name != "mysql":
        return 0
    inspector = inspect(conn)
    if "timer_checkin" not in set(inspector.get_table_names()):
        return 0  # 缺表交给紧随其后的 CREATE TABLE IF NOT EXISTS
    for fk in inspector.get_foreign_keys("timer_checkin"):
        if fk["constrained_columns"] == ["user_id"] and fk["referred_table"] == "user_account" and fk["referred_columns"] == ["id"]:
            return 0  # 已有等价外键
    conn.exec_driver_sql("ALTER TABLE timer_checkin ADD CONSTRAINT fk_checkin_user FOREIGN KEY (user_id) REFERENCES user_account (id)")
    return 1


def _pre_migrate_timer_session_user_fk(conn) -> int:
    """033 方言分派：MySQL 走 ALTER 三态钩子，SQLite 走安全表重建钩子。"""
    if conn.dialect.name == "mysql":
        return _add_mysql_timer_session_user_fk(conn)
    return _rebuild_sqlite_timer_session_add_user_fk(conn)


def _pre_migrate_timer_checkin_user_fk(conn) -> int:
    """034 方言分派：MySQL 走 ALTER 三态钩子，SQLite 走安全表重建钩子。"""
    if conn.dialect.name == "mysql":
        return _add_mysql_timer_checkin_user_fk(conn)
    return _rebuild_sqlite_timer_checkin_add_user_fk(conn)


_PRE_MIGRATION_HOOKS = {
    "008_wrong_hash_uk": _backfill_wrong_question_hash,
    "010_unify_subject_tag": _unify_subject_tags,
    "012_user_phone_nullable": _rebuild_sqlite_user_account_nullable_phone,
    "022_solve_session_model_width": _rebuild_sqlite_solve_session_model_width,
    "033_timer_session_user_fk": _pre_migrate_timer_session_user_fk,
    "034_timer_checkin_user_fk": _pre_migrate_timer_checkin_user_fk,
}


@contextmanager
def _migration_lock(engine, dialect):
    """MySQL 下通过命名建议锁串行化并发迁移，SQLite 依赖文件锁直接放行。"""
    if dialect != "mysql":
        yield
        return
    with engine.connect() as lock_conn:
        acquired = lock_conn.execute(
            text("SELECT GET_LOCK(:name, :timeout)"),
            {"name": MYSQL_MIGRATION_LOCK, "timeout": MYSQL_MIGRATION_LOCK_TIMEOUT},
        ).scalar()
        if acquired != 1:
            raise RuntimeError(f"获取 MySQL 迁移锁超时：{MYSQL_MIGRATION_LOCK}")
        try:
            yield
        finally:
            lock_conn.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": MYSQL_MIGRATION_LOCK})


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

        with _migration_lock(engine, dialect):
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
                pre_hook = _PRE_MIGRATION_HOOKS.get(version)
                try:
                    if pre_hook is not None:
                        with engine.begin() as hook_conn:
                            pre_hook(hook_conn)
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
