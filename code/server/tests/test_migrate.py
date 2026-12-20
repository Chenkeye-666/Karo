"""迁移脚本测试：001~009 全量迁移、非空存量表回填、幂等、dry-run、--stamp 基线标记及双库脚本对齐校验。"""

from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from scripts.migrate import MIGRATIONS_DIR, _migration_files, run_migrations, stamp_migrations

SCHEMA_PATH = Path(__file__).resolve().parents[1] / "schema.sql"


def _db_url(tmp_path):
    return f"sqlite:///{(tmp_path / 'mig.db').as_posix()}"


def _create_old_schema(engine):
    """构造未应用 001~010 迁移的初始旧库表结构。"""
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE timer_session ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "user_id INTEGER NOT NULL, "
            "mode VARCHAR(16) NOT NULL DEFAULT 'pomodoro', "
            "subject_tag VARCHAR(32) NOT NULL DEFAULT '未分类', "
            "status VARCHAR(16) NOT NULL DEFAULT 'ongoing', "
            "end_at DATETIME NULL"
            ")"
        )
        conn.exec_driver_sql(
            "CREATE TABLE twin_message ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "user_id INTEGER NOT NULL, "
            "role VARCHAR(16) NOT NULL, "
            "content TEXT NOT NULL, "
            "created_at DATETIME NOT NULL"
            ")"
        )
        conn.exec_driver_sql(
            "CREATE TABLE brain_file ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "user_id INTEGER NOT NULL, "
            "title VARCHAR(128) NOT NULL, "
            "file_type VARCHAR(16) NOT NULL, "
            "subject_tag VARCHAR(32) NOT NULL DEFAULT ''"
            ")"
        )
        conn.exec_driver_sql(
            "CREATE TABLE solve_session ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "user_id INTEGER NOT NULL, "
            "subject_tag VARCHAR(32) NOT NULL DEFAULT '', "
            "question_text TEXT NOT NULL, "
            "knowledge_tags TEXT NULL, "
            "created_at DATETIME NOT NULL"
            ")"
        )
        conn.exec_driver_sql(
            "CREATE TABLE wrong_question ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "user_id INTEGER NOT NULL, "
            "session_id INTEGER NULL, "
            "question_text TEXT NOT NULL"
            ")"
        )


def _columns(db_url, table_name):
    engine = create_engine(db_url)
    try:
        with engine.connect() as conn:
            rows = conn.execute(text(f"PRAGMA table_info({table_name})")).fetchall()
        return {row[1] for row in rows}
    finally:
        engine.dispose()


def _indexes(db_url, table_name):
    engine = create_engine(db_url)
    try:
        with engine.connect() as conn:
            rows = conn.execute(text(f"PRAGMA index_list({table_name})")).fetchall()
        return {row[1] for row in rows}
    finally:
        engine.dispose()


def test_migrate_applies_all_sqlite_migrations(tmp_path):
    db_url = _db_url(tmp_path)
    engine = create_engine(db_url)
    _create_old_schema(engine)
    engine.dispose()

    expected_count = len(_migration_files("sqlite"))
    applied, skipped = run_migrations(db_url)
    assert applied == expected_count and skipped == 0

    assert "planned_sec" in _columns(db_url, "timer_session")
    assert "idx_msg_user_id" in _indexes(db_url, "twin_message")
    assert {"needs_review", "updated_at"}.issubset(_columns(db_url, "solve_session"))
    assert {"subject_tag", "question_hash"}.issubset(_columns(db_url, "wrong_question"))
    assert {"idx_wrong_user_subject", "uk_wrong_user_hash"}.issubset(_indexes(db_url, "wrong_question"))
    assert "idx_session_user_status_end" in _indexes(db_url, "timer_session")


def test_migrate_idempotent(tmp_path):
    db_url = _db_url(tmp_path)
    engine = create_engine(db_url)
    _create_old_schema(engine)
    engine.dispose()

    expected_count = len(_migration_files("sqlite"))
    run_migrations(db_url)
    applied, skipped = run_migrations(db_url)
    assert applied == 0 and skipped == expected_count

    engine = create_engine(db_url)
    try:
        with engine.connect() as conn:
            count = conn.execute(text("SELECT COUNT(*) FROM schema_migration")).scalar()
        assert count == expected_count
    finally:
        engine.dispose()


def test_dry_run_no_ddl(tmp_path):
    db_url = _db_url(tmp_path)
    engine = create_engine(db_url)
    _create_old_schema(engine)
    engine.dispose()

    before = _columns(db_url, "timer_session")
    applied, skipped = run_migrations(db_url, dry_run=True)
    assert (applied, skipped) == (0, 0)
    assert _columns(db_url, "timer_session") == before


def test_stamp_baseline_and_incremental_upgrade(tmp_path):
    """已有 001 列的历史库可通过 --stamp 001_planned_sec 跳过 001，再平滑应用 002~009。"""
    db_url = _db_url(tmp_path)
    engine = create_engine(db_url)
    _create_old_schema(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE timer_session ADD COLUMN planned_sec INTEGER NULL;")
    engine.dispose()

    stamped = stamp_migrations(db_url, target="001_planned_sec")
    assert stamped == 1

    total = len(_migration_files("sqlite"))
    applied, skipped = run_migrations(db_url)
    assert applied == total - 1 and skipped == 1

    # 重复 stamp head 幂等返回 0
    assert stamp_migrations(db_url, target="head") == 0

    with pytest.raises(ValueError):
        stamp_migrations(db_url, target="999_nonexistent")
    with pytest.raises(ValueError):
        run_migrations("postgresql://localhost/karo")


def test_mysql_and_sqlite_migration_pairs_and_schema_baseline_aligned():
    """校验所有 .mysql.sql 与 .sqlite.sql 严格成对，且全部预置在 schema.sql 基线记录中。"""
    mysql_versions = [v for v, _ in _migration_files("mysql")]
    sqlite_versions = [v for v, _ in _migration_files("sqlite")]
    assert mysql_versions == sqlite_versions
    assert len(mysql_versions) >= 10

    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    for version in mysql_versions:
        assert f"'{version}'" in schema_sql, f"schema.sql 末尾 schema_migration 基线漏登记版本：{version}"
        assert (MIGRATIONS_DIR / f"{version}.mysql.sql").read_text(encoding="utf-8").strip()
        assert (MIGRATIONS_DIR / f"{version}.sqlite.sql").read_text(encoding="utf-8").strip()


def test_migrate_non_empty_legacy_wrong_question_backfills_hashes_and_handles_duplicates(tmp_path):
    """存量非空 wrong_question（含同用户多条与历史重复题干）执行 001~009 时必须先回填 hash 再建唯一索引，不报 Duplicate entry。"""
    from app.modules.solve.service import question_hash

    db_url = _db_url(tmp_path)
    engine = create_engine(db_url)
    _create_old_schema(engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO wrong_question (user_id, session_id, question_text) VALUES "
                "(1, NULL, '1 + 1 = ?'), "
                "(1, NULL, '2 + 2 = ?'), "
                "(1, NULL, '1　+　1 = ?'), "
                "(2, NULL, '1 + 1 = ?')"
            )
        )
    engine.dispose()

    expected_count = len(_migration_files("sqlite"))
    applied, skipped = run_migrations(db_url)
    assert applied == expected_count and skipped == 0

    engine = create_engine(db_url)
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT id, user_id, question_text, question_hash FROM wrong_question ORDER BY id ASC")
            ).fetchall()
    finally:
        engine.dispose()

    assert len(rows) == 4
    # 每行均有 64 位非空 hex hash，且 (user_id, question_hash) 全部唯一
    pairs = set()
    for _, uid, _, h in rows:
        assert len(h) == 64 and all(c in "0123456789abcdef" for c in h)
        pairs.add((uid, h))
    assert len(pairs) == 4

    # 首条与无重复行严格等于 solve.service.question_hash，跨用户同题干不冲突
    assert rows[0][3] == question_hash("1 + 1 = ?")
    assert rows[1][3] == question_hash("2 + 2 = ?")
    assert rows[3][3] == question_hash("1 + 1 = ?")
    # 用户 1 第 3 条历史重复题干未丢失且生成确定性不冲突指纹
    assert rows[2][3] != rows[0][3]


def test_migrate_010_unifies_legacy_subject_tags_across_four_tables(tmp_path):
    """010_unify_subject_tag 将 4 表存量「高数」（含首尾空白）归并为「数学」、空白归并为「未分类」，修剪标准科空白且不破坏未知旧值。"""
    db_url = _db_url(tmp_path)
    engine = create_engine(db_url)
    _create_old_schema(engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO timer_session (user_id, mode, subject_tag, status) VALUES "
                "(1, 'focus', '高数', 'completed'), (1, 'focus', ' 高数 ', 'completed'), "
                "(1, 'focus', '', 'completed'), (1, 'focus', ' 英语 ', 'completed')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO brain_file (user_id, title, file_type, subject_tag) VALUES "
                "(1, 'a.txt', 'txt', ' 高数 '), (1, 'b.txt', 'txt', '   '), "
                "(1, 'c.txt', 'txt', '政治 '), (1, 'd.txt', 'txt', '线代')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO solve_session (user_id, subject_tag, question_text, created_at) VALUES "
                "(1, '高数', 'q1', '2026-12-01 00:00:00'), (1, '', 'q2', '2026-12-01 00:00:00')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO wrong_question (user_id, session_id, question_text) VALUES "
                "(1, NULL, 'wq1')"
            )
        )
    engine.dispose()

    run_migrations(db_url)

    engine = create_engine(db_url)
    try:
        with engine.connect() as conn:
            t_tags = [r[0] for r in conn.execute(text("SELECT subject_tag FROM timer_session ORDER BY id")).fetchall()]
            b_tags = [r[0] for r in conn.execute(text("SELECT subject_tag FROM brain_file ORDER BY id")).fetchall()]
            s_tags = [r[0] for r in conn.execute(text("SELECT subject_tag FROM solve_session ORDER BY id")).fetchall()]
            w_tags = [r[0] for r in conn.execute(text("SELECT subject_tag FROM wrong_question ORDER BY id")).fetchall()]
    finally:
        engine.dispose()

    assert t_tags == ["数学", "数学", "未分类", "英语"]
    assert b_tags == ["数学", "未分类", "政治", "线代"]
    assert s_tags == ["数学", "未分类"]
    assert w_tags == ["未分类"]
