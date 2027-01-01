"""迁移脚本测试：001~009 全量迁移、非空存量表回填、幂等、dry-run、--stamp 基线标记及双库脚本对齐校验。"""

from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from scripts.migrate import MIGRATIONS_DIR, _migration_files, run_migrations, stamp_migrations

SCHEMA_PATH = Path(__file__).resolve().parents[1] / "schema.sql"


def _db_url(tmp_path):
    return f"sqlite:///{(tmp_path / 'mig.db').as_posix()}"


def _create_old_schema(engine):
    """构造未应用 001~022 迁移的初始旧库表结构。"""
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
            "start_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "end_at DATETIME NULL, "
            "target_end_at DATETIME NULL, "
            "paused_at DATETIME NULL, "
            "paused_sec INTEGER NOT NULL DEFAULT 0, "
            "duration_sec INTEGER NULL, "
            "interrupted TINYINT(1) NOT NULL DEFAULT 0, "
            "cutoff_by_max_duration TINYINT(1) NOT NULL DEFAULT 0, "
            "interrupt_count INTEGER NOT NULL DEFAULT 0, "
            "created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP"
            ")"
        )
        conn.exec_driver_sql(
            "CREATE TABLE timer_checkin ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "user_id INTEGER NOT NULL, "
            "checkin_date DATE NOT NULL, "
            "streak INTEGER NOT NULL DEFAULT 1, "
            "total_days INTEGER NOT NULL DEFAULT 1, "
            "created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "UNIQUE (user_id, checkin_date)"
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
        conn.exec_driver_sql(
            "CREATE TABLE palace_item ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "room_id INTEGER NOT NULL, "
            "user_id INTEGER NOT NULL, "
            "item_type VARCHAR(32) NOT NULL, "
            "link_type VARCHAR(16) NOT NULL DEFAULT 'none', "
            "link_id INTEGER NULL"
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
    assert len(mysql_versions) >= 32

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
        # 先建 user_account(id=1)，避免 033 补 timer_session 外键后 foreign_key_check 报孤儿
        conn.execute(text("INSERT INTO user_account (phone, nickname) VALUES ('13800000010', '科目归一老用户')"))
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


def test_migrate_021_022_palace_link_idx_and_solve_model_width_rebuild(tmp_path):
    """021 建 palace_item 索引；022 钩子重建 solve_session 到 VARCHAR(64) 并保留 user_id 外键与存量数据；幂等。"""
    db_url = _db_url(tmp_path)
    engine = create_engine(db_url)
    _create_old_schema(engine)
    with engine.begin() as conn:
        # 丢弃极简 solve_session，重建 022 前真实旧表（完整 14 列 + model 32 宽 + user_id 外键）
        conn.exec_driver_sql("DROP TABLE solve_session")
        conn.exec_driver_sql(
            "CREATE TABLE solve_session ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "user_id INTEGER NOT NULL, "
            "subject_tag VARCHAR(32) NOT NULL DEFAULT '未分类', "
            "source VARCHAR(16) NOT NULL DEFAULT 'manual', "
            "question_text TEXT NOT NULL, "
            "image_url VARCHAR(255) NOT NULL DEFAULT '', "
            "solution_steps TEXT NULL, "
            "final_answer TEXT NULL, "
            "knowledge_tags TEXT NULL, "
            "model VARCHAR(32) NOT NULL DEFAULT '', "
            "status VARCHAR(16) NOT NULL DEFAULT 'solving', "
            "created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "CONSTRAINT fk_solve_user FOREIGN KEY (user_id) REFERENCES user_account (id)"
            ")"
        )
        conn.execute(text("INSERT INTO user_account (phone, nickname) VALUES ('13800138444', '老同学')"))
        conn.execute(
            text(
                "INSERT INTO solve_session (user_id, subject_tag, question_text, model, created_at) VALUES "
                "(1, '数学', 'q1', 'gpt-4o-mini', '2026-12-01 00:00:00'), "
                "(1, '数学', 'q2', 'mmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmm', '2026-12-01 00:00:01')"
            )
        )
        conn.execute(
            text("INSERT INTO palace_item (room_id, user_id, item_type, link_type, link_id) VALUES (1, 1, 'frame', 'note', 1)")
        )
    engine.dispose()

    expected_count = len(_migration_files("sqlite"))
    applied, skipped = run_migrations(db_url)
    assert applied == expected_count and skipped == 0
    assert run_migrations(db_url)[0] == 0  # 幂等

    engine = create_engine(db_url)
    try:
        with engine.begin() as conn:
            model_type = next(
                r[2] for r in conn.execute(text("PRAGMA table_info(solve_session)")).fetchall() if r[1] == "model"
            )
            assert "64" in str(model_type).upper(), model_type
            fk_rows = conn.execute(text("PRAGMA foreign_key_list(solve_session)")).fetchall()
            assert any(r[2] == "user_account" and r[3] == "user_id" and r[4] == "id" for r in fk_rows), fk_rows
            rows = conn.execute(text("SELECT id, user_id, question_text, model FROM solve_session ORDER BY id")).fetchall()
            assert rows == [(1, 1, "q1", "gpt-4o-mini"), (2, 1, "q2", "m" * 32)], rows
            conn.exec_driver_sql("PRAGMA foreign_keys = ON")
            assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []
            assert "idx_solve_user_time" in {r[1] for r in conn.execute(text("PRAGMA index_list(solve_session)")).fetchall()}
            assert "idx_item_user_link" in {r[1] for r in conn.execute(text("PRAGMA index_list(palace_item)")).fetchall()}
    finally:
        engine.dispose()


def test_migrate_023_solve_ocr_record(tmp_path):
    """023 新建 solve_ocr_record（SQLite 侧仅有 user_id+image_hash 唯一约束；idx_ocr_user_time 索引仅 MySQL 侧存在），幂等且外键健康。"""
    from sqlalchemy.exc import IntegrityError

    db_url = _db_url(tmp_path)
    engine = create_engine(db_url)
    _create_old_schema(engine)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO user_account (phone, nickname) VALUES ('13800138555', 'V04老用户')"))
    engine.dispose()

    run_migrations(db_url)
    assert run_migrations(db_url)[0] == 0  # 幂等

    assert {"id", "user_id", "image_hash", "image_url", "question_text", "uncertain_segments", "created_at"}.issubset(
        _columns(db_url, "solve_ocr_record")
    )

    engine = create_engine(db_url)
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("PRAGMA foreign_keys = ON")
            conn.execute(
                text(
                    "INSERT INTO solve_ocr_record (user_id, image_hash, image_url, question_text) "
                    "VALUES (1, 'h1', '/uploads/solve/1/a.png', '题干甲')"
                )
            )
            assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []
        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO solve_ocr_record (user_id, image_hash, image_url, question_text) "
                        "VALUES (1, 'h1', '/uploads/solve/1/b.png', '重复')"
                    )
                )
    finally:
        engine.dispose()


def test_migrate_024_solve_session_hints(tmp_path):
    """024 给 solve_session 加 hints 列（sqlite 为 TEXT）；不预建该列；幂等。"""
    db_url = _db_url(tmp_path)
    engine = create_engine(db_url)
    _create_old_schema(engine)
    engine.dispose()

    assert "hints" not in _columns(db_url, "solve_session")  # 旧库不预建

    run_migrations(db_url)
    assert run_migrations(db_url)[0] == 0  # 幂等

    assert "hints" in _columns(db_url, "solve_session")

    engine = create_engine(db_url)
    try:
        with engine.connect() as conn:
            hints_type = next(
                r[2] for r in conn.execute(text("PRAGMA table_info(solve_session)")).fetchall() if r[1] == "hints"
            )
            assert "TEXT" in str(hints_type).upper(), hints_type
    finally:
        engine.dispose()


def test_migrate_025_palace_reward_log(tmp_path):
    """025 新建 palace_reward_log（user_id+achievement_code 唯一键）；不预建该表；幂等。"""
    from sqlalchemy.exc import IntegrityError

    db_url = _db_url(tmp_path)
    engine = create_engine(db_url)
    _create_old_schema(engine)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO user_account (phone, nickname) VALUES ('13800138666', 'V05老用户')"))
    engine.dispose()

    run_migrations(db_url)
    assert run_migrations(db_url)[0] == 0  # 幂等

    assert {"id", "user_id", "achievement_code", "status", "item_id", "granted_at", "created_at"}.issubset(
        _columns(db_url, "palace_reward_log")
    )

    engine = create_engine(db_url)
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("PRAGMA foreign_keys = ON")
            conn.execute(
                text(
                    "INSERT INTO palace_reward_log (user_id, achievement_code, status) "
                    "VALUES (1, 'first_focus', 'granted')"
                )
            )
            assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []
        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO palace_reward_log (user_id, achievement_code, status) "
                        "VALUES (1, 'first_focus', 'pending_slot')"
                    )
                )
    finally:
        engine.dispose()


def test_migrate_026_029_v03_tables(tmp_path):
    """026~029 建 brain_flashcard / data_subject_request / los_event / los_profile（幂等且外键健康）。"""
    from sqlalchemy.exc import IntegrityError

    db_url = _db_url(tmp_path)
    engine = create_engine(db_url)
    _create_old_schema(engine)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO user_account (phone, nickname) VALUES ('13800138777', 'V03老用户')"))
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


def test_migrate_030_032_v10_los_tables(tmp_path):
    """030~032 建 los_rule / los_signal / los_signal_feedback（幂等、外键健康且唯一约束生效）。"""
    from sqlalchemy.exc import IntegrityError

    db_url = _db_url(tmp_path)
    engine = create_engine(db_url)
    _create_old_schema(engine)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO user_account (phone, nickname) VALUES ('13800138888', 'V10老用户')"))
    engine.dispose()

    run_migrations(db_url)
    assert run_migrations(db_url)[0] == 0

    assert {"id", "code", "name", "target_module", "signal_type", "cooldown_hours", "daily_limit", "priority", "enabled"}.issubset(
        _columns(db_url, "los_rule")
    )
    assert {"id", "user_id", "rule_code", "source", "target_module", "title", "content", "status", "dedup_key"}.issubset(
        _columns(db_url, "los_signal")
    )
    assert {"id", "user_id", "signal_id", "action", "note", "created_at"}.issubset(
        _columns(db_url, "los_signal_feedback")
    )

    engine = create_engine(db_url)
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("PRAGMA foreign_keys = ON")
            conn.execute(
                text(
                    "INSERT INTO los_rule (code, name, target_module, signal_type) "
                    "VALUES ('crushed_care', '低落安抚', 'twin', 'emotional_care')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO los_signal (user_id, rule_code, source, target_module, signal_type, title, content, dedup_key) "
                    "VALUES (1, 'crushed_care', 'rule', 'twin', 'emotional_care', '慢一点', '休息一下', 'crushed_care:2026-12-31')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO los_signal_feedback (user_id, signal_id, action, note) "
                    "VALUES (1, 1, 'accepted', '好的')"
                )
            )
            assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []

        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO los_signal (user_id, rule_code, source, target_module, signal_type, title, content, dedup_key) "
                        "VALUES (1, 'crushed_care', 'rule', 'twin', 'emotional_care', '重复', '重复', 'crushed_care:2026-12-31')"
                    )
                )

        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO los_signal_feedback (user_id, signal_id, action) "
                        "VALUES (1, 1, 'dismissed')"
                    )
                )
    finally:
        engine.dispose()


def test_migrate_033_034_timer_user_fk(tmp_path):
    """033/034 给 timer_session / timer_checkin 补 user_id 外键（SQLite 走安全表重建钩子），存量数据不变、幂等。"""
    db_url = _db_url(tmp_path)
    engine = create_engine(db_url)
    _create_old_schema(engine)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO user_account (phone, nickname) VALUES ('13800138999', 'FK老用户')"))
        conn.execute(
            text("INSERT INTO timer_session (user_id, subject_tag, status, start_at) VALUES (1, '数学', 'completed', '2026-12-01 00:00:00')")
        )
        conn.execute(
            text("INSERT INTO timer_checkin (user_id, checkin_date, streak, total_days) VALUES (1, '2026-12-01', 3, 3)")
        )
    engine.dispose()

    run_migrations(db_url)
    assert run_migrations(db_url)[0] == 0  # 幂等

    engine = create_engine(db_url)
    try:
        with engine.begin() as conn:
            sess_fk = conn.execute(text("PRAGMA foreign_key_list(timer_session)")).fetchall()
            assert any(r[2] == "user_account" and r[3] == "user_id" and r[4] == "id" for r in sess_fk), sess_fk
            checkin_fk = conn.execute(text("PRAGMA foreign_key_list(timer_checkin)")).fetchall()
            assert any(r[2] == "user_account" and r[3] == "user_id" and r[4] == "id" for r in checkin_fk), checkin_fk
            conn.exec_driver_sql("PRAGMA foreign_keys = ON")
            assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []
            sess_rows = conn.execute(text("SELECT user_id, subject_tag, status FROM timer_session ORDER BY id")).fetchall()
            assert sess_rows == [(1, "数学", "completed")], sess_rows
            checkin_rows = conn.execute(text("SELECT user_id, checkin_date, streak, total_days FROM timer_checkin ORDER BY id")).fetchall()
            assert checkin_rows == [(1, "2026-12-01", 3, 3)], checkin_rows
    finally:
        engine.dispose()
