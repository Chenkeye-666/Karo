"""迁移脚本测试：001~009 全量迁移、非空存量表回填、幂等、dry-run、--stamp 基线标记及双库脚本对齐校验。"""

from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from scripts.migrate import MIGRATIONS_DIR, _migration_files, run_migrations, stamp_migrations

SCHEMA_PATH = Path(__file__).resolve().parents[1] / "schema.sql"


def _db_url(tmp_path):
    return f"sqlite:///{(tmp_path / 'mig.db').as_posix()}"


def _create_old_schema(engine):
    """构造未应用 001~020 迁移的初始旧库表结构。"""
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE user_account ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "phone VARCHAR(20) NOT NULL UNIQUE, "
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
        conn.exec_driver_sql(
            "CREATE TABLE user_device ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "user_id INTEGER NOT NULL, "
            "device_id VARCHAR(64) NOT NULL, "
            "platform VARCHAR(16) NOT NULL DEFAULT '', "
            "last_active_at DATETIME NULL, "
            "revoked_at DATETIME NULL, "
            "created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP"
            ")"
        )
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
            "CREATE TABLE twin_profile ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "user_id INTEGER NOT NULL UNIQUE, "
            "avatar_id VARCHAR(32) NOT NULL DEFAULT 'a1', "
            "emotion VARCHAR(16) NOT NULL DEFAULT 'calm', "
            "intimacy INTEGER NOT NULL DEFAULT 0, "
            "mood_today VARCHAR(16) NOT NULL DEFAULT ''"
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
            "CREATE TABLE brain_note ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "user_id INTEGER NOT NULL, "
            "title VARCHAR(128) NOT NULL, "
            "content_md TEXT NOT NULL, "
            "version INTEGER NOT NULL DEFAULT 1, "
            "created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP"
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
    assert len(mysql_versions) >= 24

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


def test_migrate_011_012_user_oauth_and_nullable_phone_preserves_data_and_fks(tmp_path):
    """011 + 012 建 user_oauth 且重建 SQLite user_account 令 phone 允许多个 NULL，同时保留存量数据、唯一索引与子表外键。"""
    from sqlalchemy.exc import IntegrityError

    db_url = _db_url(tmp_path)
    engine = create_engine(db_url)
    _create_old_schema(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE user_profile ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "user_id INTEGER NOT NULL UNIQUE, "
            "FOREIGN KEY (user_id) REFERENCES user_account (id)"
            ")"
        )
        conn.execute(text("INSERT INTO user_account (phone, nickname) VALUES ('13800138000', '老同学')"))
        conn.execute(text("INSERT INTO user_profile (user_id) VALUES (1)"))
    engine.dispose()

    run_migrations(db_url)
    # 再次运行完全幂等
    assert run_migrations(db_url)[0] == 0

    engine = create_engine(db_url)
    try:
        with engine.begin() as conn:
            # 1. 原数据保留完整
            old = conn.execute(text("SELECT id, phone, nickname FROM user_account WHERE id = 1")).fetchone()
            assert old == (1, "13800138000", "老同学")

            # 2. 支持多个微信用户 phone=NULL 且可写入 user_oauth
            conn.execute(text("INSERT INTO user_account (phone, nickname) VALUES (NULL, '微信A'), (NULL, '微信B')"))
            conn.execute(
                text(
                    "INSERT INTO user_oauth (user_id, provider, openid, unionid) "
                    "VALUES (2, 'wechat', 'openid_a', ''), (3, 'wechat', 'openid_b', 'u_b')"
                )
            )
            assert conn.execute(text("SELECT COUNT(*) FROM user_account WHERE phone IS NULL")).scalar() == 2
            assert conn.execute(text("SELECT COUNT(*) FROM user_oauth")).scalar() == 2

            # 3. 外键完整性检查零异常
            conn.exec_driver_sql("PRAGMA foreign_keys = ON")
            assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []

        # 4. 非空手机号唯一约束依然生效
        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(text("INSERT INTO user_account (phone, nickname) VALUES ('13800138000', '重复')"))
    finally:
        engine.dispose()


def test_migrate_013_014_ai_daily_quota_and_device_token_version(tmp_path):
    """013 + 014 建 ai_daily_quota 表并为存量 user_device 补齐 token_version=1 默认值。"""
    from sqlalchemy.exc import IntegrityError

    db_url = _db_url(tmp_path)
    engine = create_engine(db_url)
    _create_old_schema(engine)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO user_account (phone, nickname) VALUES ('13800138111', '设备老用户')"))
        conn.execute(text("INSERT INTO user_device (user_id, device_id, platform) VALUES (1, 'dev-old', 'ios')"))
    engine.dispose()

    run_migrations(db_url)
    assert run_migrations(db_url)[0] == 0

    engine = create_engine(db_url)
    try:
        with engine.begin() as conn:
            ver = conn.execute(text("SELECT token_version FROM user_device WHERE device_id = 'dev-old'")).scalar()
            assert ver == 1

            conn.execute(
                text(
                    "INSERT INTO ai_daily_quota (user_id, quota_date, scope, used_count) "
                    "VALUES (1, '2026-12-20', 'llm', 2), (1, '2026-12-20', 'ocr', 1)"
                )
            )
            assert conn.execute(text("SELECT COUNT(*) FROM ai_daily_quota")).scalar() == 2

        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO ai_daily_quota (user_id, quota_date, scope, used_count) "
                        "VALUES (1, '2026-12-20', 'llm', 3)"
                    )
                )
    finally:
        engine.dispose()


def test_migrate_015_018_brain_soft_delete_and_twin_daily_login(tmp_path):
    """015~018 为 brain_file/brain_note 补 deleted_at 与 updated_at 索引，为 twin_profile 补 last_daily_login_date。"""
    db_url = _db_url(tmp_path)
    engine = create_engine(db_url)
    _create_old_schema(engine)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO user_account (phone, nickname) VALUES ('13800138222', 'W7老用户')"))
        conn.execute(text("INSERT INTO brain_file (user_id, title, file_type, subject_tag) VALUES (1, '旧讲义.txt', 'txt', '数学')"))
        conn.execute(text("INSERT INTO brain_note (user_id, title, content_md) VALUES (1, '旧笔记', '# 正文')"))
        conn.execute(text("INSERT INTO twin_profile (user_id, avatar_id, emotion, intimacy) VALUES (1, 'a2', 'calm', 6)"))
    engine.dispose()

    run_migrations(db_url)
    assert run_migrations(db_url)[0] == 0

    assert "deleted_at" in _columns(db_url, "brain_file")
    assert "deleted_at" in _columns(db_url, "brain_note")
    assert "idx_note_user_updated" in _indexes(db_url, "brain_note")
    assert "last_daily_login_date" in _columns(db_url, "twin_profile")

    engine = create_engine(db_url)
    try:
        with engine.connect() as conn:
            assert conn.execute(text("SELECT deleted_at FROM brain_file WHERE id = 1")).scalar() is None
            assert conn.execute(text("SELECT deleted_at FROM brain_note WHERE id = 1")).scalar() is None
            assert conn.execute(text("SELECT last_daily_login_date FROM twin_profile WHERE user_id = 1")).scalar() == ""
    finally:
        engine.dispose()


def test_migrate_019_020_twin_memory_and_notification_log(tmp_path):
    """019 + 020 建 twin_memory（含 user_id+content_hash 唯一约束）与 notification_log，幂等且外键健康。"""
    from sqlalchemy.exc import IntegrityError

    db_url = _db_url(tmp_path)
    engine = create_engine(db_url)
    _create_old_schema(engine)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO user_account (phone, nickname) VALUES ('13800138333', 'V03老用户')"))
    engine.dispose()

    run_migrations(db_url)
    assert run_migrations(db_url)[0] == 0

    assert {"id", "user_id", "memory_type", "content", "content_hash", "source_message_id"}.issubset(
        _columns(db_url, "twin_memory")
    )
    assert {"id", "user_id", "scene", "title", "content", "local_date", "status"}.issubset(
        _columns(db_url, "notification_log")
    )

    engine = create_engine(db_url)
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("PRAGMA foreign_keys = ON")
            conn.execute(
                text(
                    "INSERT INTO twin_memory (user_id, memory_type, content, content_hash) "
                    "VALUES (1, 'weakness', '中值定理容易忘条件', 'hash_abc')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO notification_log (user_id, scene, title, content, local_date) "
                    "VALUES (1, 'care_crushed', '先缓口气', '休息一下', '2026-12-21')"
                )
            )
            assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []

        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO twin_memory (user_id, memory_type, content, content_hash) "
                        "VALUES (1, 'weakness', '重复内容', 'hash_abc')"
                    )
                )
    finally:
        engine.dispose()


def test_migrate_030_033_v03_skeleton_tables(tmp_path):
    """030~033 建 brain_flashcard / data_subject_request / los_event / los_profile（预留 021~029 给后端 C）。"""
    from sqlalchemy.exc import IntegrityError

    db_url = _db_url(tmp_path)
    engine = create_engine(db_url)
    _create_old_schema(engine)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO user_account (phone, nickname) VALUES ('13800138444', 'V03骨架用户')"))
    engine.dispose()

    run_migrations(db_url)
    assert run_migrations(db_url)[0] == 0

    assert {"id", "user_id", "source_type", "subject_tag", "front", "back", "ease_factor", "interval_days", "due_at"}.issubset(
        _columns(db_url, "brain_flashcard")
    )
    assert {"id", "user_id", "request_type", "status", "scheduled_at", "result_summary"}.issubset(
        _columns(db_url, "data_subject_request")
    )
    assert {"id", "user_id", "event_name", "event_id", "source_module", "schema_version", "payload"}.issubset(
        _columns(db_url, "los_event")
    )
    assert {"id", "user_id", "focus_summary", "weakness_summary", "emotion_summary", "review_summary"}.issubset(
        _columns(db_url, "los_profile")
    )

    engine = create_engine(db_url)
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("PRAGMA foreign_keys = ON")
            conn.execute(
                text(
                    "INSERT INTO brain_flashcard (user_id, subject_tag, front, back) "
                    "VALUES (1, '数学', '罗尔定理条件？', '闭区间连续、开区间可导、端点值相等')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO data_subject_request (user_id, request_type, status) "
                    "VALUES (1, 'export', 'pending')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO los_event (user_id, event_name, event_id, source_module) "
                    "VALUES (1, 'timer.completed', 'evt-1', 'timer')"
                )
            )
            conn.execute(text("INSERT INTO los_profile (user_id, last_event_id) VALUES (1, 1)"))
            assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []

        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO los_event (user_id, event_name, event_id, source_module) "
                        "VALUES (1, 'timer.completed', 'evt-1', 'timer')"
                    )
                )

        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(text("INSERT INTO los_profile (user_id) VALUES (1)"))
    finally:
        engine.dispose()
