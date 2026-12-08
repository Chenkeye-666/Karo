"""迁移脚本测试：planned_sec 列迁移、幂等、dry-run 无副作用。"""

from sqlalchemy import create_engine, text

from scripts.migrate import run_migrations


def _db_url(tmp_path):
    return f"sqlite:///{(tmp_path / 'mig.db').as_posix()}"


def _create_old_timer_session(engine):
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE timer_session ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "user_id INTEGER NOT NULL, "
            "mode VARCHAR(16) NOT NULL DEFAULT 'pomodoro'"
            ")"
        ))


def _columns(db_url):
    engine = create_engine(db_url)
    try:
        with engine.connect() as conn:
            rows = conn.execute(text("PRAGMA table_info(timer_session)")).fetchall()
        return {row[1] for row in rows}
    finally:
        engine.dispose()


def test_migrate_adds_planned_sec(tmp_path):
    db_url = _db_url(tmp_path)
    engine = create_engine(db_url)
    _create_old_timer_session(engine)
    engine.dispose()

    applied, skipped = run_migrations(db_url)
    assert applied == 1

    assert "planned_sec" in _columns(db_url)


def test_migrate_idempotent(tmp_path):
    db_url = _db_url(tmp_path)
    engine = create_engine(db_url)
    _create_old_timer_session(engine)
    engine.dispose()

    run_migrations(db_url)
    applied, skipped = run_migrations(db_url)
    assert applied == 0

    engine = create_engine(db_url)
    with engine.connect() as conn:
        count = conn.execute(text("SELECT COUNT(*) FROM schema_migration")).scalar()
    engine.dispose()
    assert count == 1


def test_dry_run_no_ddl(tmp_path):
    db_url = _db_url(tmp_path)
    engine = create_engine(db_url)
    _create_old_timer_session(engine)
    engine.dispose()

    before = _columns(db_url)
    applied, skipped = run_migrations(db_url, dry_run=True)
    assert (applied, skipped) == (0, 0)
    assert _columns(db_url) == before
