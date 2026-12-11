"""已落地表（account 3 表 + timer 2 表 + twin 2 表 + brain 4 表）的模型 DDL 与 schema.sql 一致性测试。

比对：列名集合、类型族（沿用 _norm）、可空性、索引（名称 + 列顺序）、唯一约束（名称 + 列顺序）。
不比对：列默认值（server_default 与 Python default 并存，语义不同）、ENUM(...) 与 VARCHAR(16) 字面差异
（_norm 已归为字符串族）、DATETIME 精度 (3)、外键（见 FOREIGN_KEY_EXEMPT 豁免）、ENGINE / CHARSET / COMMENT。
总原则：DDL 以 schema.sql 为准，模型仅用于本地 SQLite 建表。
"""

import re
from pathlib import Path

from sqlalchemy import UniqueConstraint
from sqlalchemy.dialects import mysql
from sqlalchemy.schema import CreateTable

from app.modules.account.models import UserAccount, UserDevice, UserProfile
from app.modules.brain.models import BrainChunk, BrainDiary, BrainFile, BrainNote
from app.modules.timer.models import TimerSession, TimerCheckin
from app.modules.twin.models import TwinMessage, TwinProfile

# 只有 schema.sql 没有 Model 的表，待各模块 Model 落地后纳入（不要用静默 skip）
SKIPPED_TABLES = [
    "solve_session", "wrong_question",
    "palace_room", "palace_item", "palace_skin",
]

# 外键豁免：schema.sql 引用 user_account(id)，但 user_account 无 ORM 模型（account 模块 models.py 是占位注释），
# 模型侧声明 ForeignKey 会让 create_all 抛 NoReferencedTableError；故外键以 schema.sql 为准，模型侧不声明。
FOREIGN_KEY_EXEMPT = {
    "timer_session": "fk_session_user -> user_account(id)：user_account 无 ORM 模型，模型侧声明 ForeignKey 会让 create_all 抛 NoReferencedTableError",
    "timer_checkin": "fk_checkin_user -> user_account(id)：同上",
}

SCHEMA_PATH = Path(__file__).resolve().parents[1] / "schema.sql"

_CONSTRAINT_WORDS = {"PRIMARY", "UNIQUE", "KEY", "CONSTRAINT", "FOREIGN", "CREATE"}


def _norm(type_str):
    # 字符串族忽略长度；整型族合并 INT/INTEGER；DATETIME 忽略精度；BIGINT/BIGINTUNSIGNED 不合并（unsigned 是真差异）
    s = type_str.upper().replace(" ", "")
    if s.startswith("ENUM(") or s.startswith(("VARCHAR", "CHAR")) or s.endswith("TEXT"):
        return "VARCHAR"
    if s in ("BOOL", "BOOLEAN", "TINYINT(1)"):
        return "BOOL"
    if s.startswith("DATETIME"):
        return "DATETIME"
    if s in ("INT", "INTEGER"):
        return "INT"
    return s


def _parse_columns(block):
    columns = {}
    for raw in block.splitlines():
        line = raw.strip().rstrip(",").strip()
        if not line:
            continue
        m = re.match(r"^`?(\w+)`?\s+(.+)$", line)
        if not m:
            continue
        name = m.group(1)
        if name.upper() in _CONSTRAINT_WORDS:
            continue
        rest = m.group(2)
        tm = re.match(r"(.+?)\s+(NOT\s+NULL|NULL)\b", rest, re.IGNORECASE)
        if tm:
            type_str = tm.group(1).strip()
            not_null = tm.group(2).upper().replace(" ", "") == "NOTNULL"
        else:
            type_str = rest.strip()
            not_null = False
        columns[name] = (type_str, not_null)
    return columns


def _schema_block(table_name):
    text = SCHEMA_PATH.read_text(encoding="utf-8")
    pattern = re.compile(
        r"CREATE TABLE IF NOT EXISTS\s+" + re.escape(table_name) + r"\s*\((.*?)\)\s*ENGINE",
        re.IGNORECASE | re.DOTALL,
    )
    m = pattern.search(text)
    assert m, f"schema.sql 未找到表 {table_name}"
    return m.group(1)


def _model_columns(model):
    ddl = str(CreateTable(model.__table__).compile(dialect=mysql.dialect()))
    return _parse_columns(ddl)


def _schema_columns(table_name):
    return _parse_columns(_schema_block(table_name))


def _model_indexes(model):
    plain = {}
    unique = {}
    for idx in model.__table__.indexes:
        target = unique if idx.unique else plain
        target[idx.name] = tuple(col.name for col in idx.columns)
    for cons in model.__table__.constraints:
        if isinstance(cons, UniqueConstraint):
            unique[cons.name] = tuple(col.name for col in cons.columns)
    return plain, unique


def _schema_indexes(table_name):
    plain = {}
    unique = {}
    for raw in _schema_block(table_name).splitlines():
        line = raw.strip().rstrip(",").strip()
        m = re.match(r"^(UNIQUE\s+)?KEY\s+(\w+)\s*\((.+?)\)", line, re.IGNORECASE)
        if not m:
            continue
        name = m.group(2)
        cols = tuple(c.strip() for c in m.group(3).split(","))
        if m.group(1) is not None:
            unique[name] = cols
        else:
            plain[name] = cols
    return plain, unique


def _assert_consistent(table_name, model):
    model_cols = _model_columns(model)
    schema_cols = _schema_columns(table_name)

    only_model = set(model_cols) - set(schema_cols)
    only_schema = set(schema_cols) - set(model_cols)
    attr_diff = []
    for name in sorted(set(model_cols) & set(schema_cols)):
        mt, mn = model_cols[name]
        st, sn = schema_cols[name]
        if _norm(mt) != _norm(st) or mn != sn:
            attr_diff.append(
                f"{name}: 模型({mt}, {'NOT NULL' if mn else 'NULL'}) vs schema({st}, {'NOT NULL' if sn else 'NULL'})"
            )

    problems = []
    if only_model:
        problems.append(f"只在模型侧: {sorted(only_model)}")
    if only_schema:
        problems.append(f"只在 schema 侧: {sorted(only_schema)}")
    if attr_diff:
        problems.append("属性不一致: " + "; ".join(attr_diff))

    model_plain, model_unique = _model_indexes(model)
    schema_plain, schema_unique = _schema_indexes(table_name)
    for label, m_idx, s_idx in (("索引", model_plain, schema_plain), ("唯一约束", model_unique, schema_unique)):
        only_m = set(m_idx) - set(s_idx)
        only_s = set(s_idx) - set(m_idx)
        order_diff = []
        for name in sorted(set(m_idx) & set(s_idx)):
            if m_idx[name] != s_idx[name]:
                order_diff.append(f"{name}: 模型{m_idx[name]} vs schema{s_idx[name]}")
        if only_m:
            problems.append(f"{label}只在模型侧: {sorted(only_m)}")
        if only_s:
            problems.append(f"{label}只在 schema 侧: {sorted(only_s)}")
        if order_diff:
            problems.append(f"{label}列序不一致: " + "; ".join(order_diff))

    assert not problems, f"{table_name} 模型与 schema.sql 不一致:\n" + "\n".join(problems)


def test_user_account_consistency():
    _assert_consistent("user_account", UserAccount)


def test_user_profile_consistency():
    _assert_consistent("user_profile", UserProfile)


def test_user_device_consistency():
    _assert_consistent("user_device", UserDevice)


def test_twin_profile_consistency():
    _assert_consistent("twin_profile", TwinProfile)


def test_twin_message_consistency():
    _assert_consistent("twin_message", TwinMessage)


def test_brain_file_consistency():
    _assert_consistent("brain_file", BrainFile)


def test_brain_note_consistency():
    _assert_consistent("brain_note", BrainNote)


def test_brain_diary_consistency():
    _assert_consistent("brain_diary", BrainDiary)


def test_brain_chunk_consistency():
    _assert_consistent("brain_chunk", BrainChunk)


def test_timer_session_consistency():
    _assert_consistent("timer_session", TimerSession)


def test_timer_checkin_consistency():
    _assert_consistent("timer_checkin", TimerCheckin)


def test_timer_session_indexes_match():
    m_plain, _ = _model_indexes(TimerSession)
    s_plain, _ = _schema_indexes("timer_session")
    assert set(m_plain) == set(s_plain)
    assert m_plain["idx_session_user_status"] == ("user_id", "status")
    assert m_plain["idx_session_user_start"] == ("user_id", "start_at")


def test_timer_checkin_unique_match():
    _, m_unique = _model_indexes(TimerCheckin)
    _, s_unique = _schema_indexes("timer_checkin")
    assert set(m_unique) == set(s_unique)
    assert m_unique["uk_checkin_user_date"] == ("user_id", "checkin_date")


def test_foreign_key_exempt_guard():
    for table_name in ("timer_session", "timer_checkin"):
        assert table_name in FOREIGN_KEY_EXEMPT, f"{table_name} 缺外键豁免登记，请加入 FOREIGN_KEY_EXEMPT"
        block = _schema_block(table_name)
        assert re.search(r"FOREIGN KEY", block, re.IGNORECASE), f"{table_name} schema 应含 FOREIGN KEY"
    assert len(TimerSession.__table__.foreign_keys) == 0, "TimerSession 模型侧不应声明 ForeignKey，请从 FOREIGN_KEY_EXEMPT 移除"
    assert len(TimerCheckin.__table__.foreign_keys) == 0, "TimerCheckin 模型侧不应声明 ForeignKey，请从 FOREIGN_KEY_EXEMPT 移除"


def test_cutoff_by_max_duration_present_both_sides():
    model_cols = set(_model_columns(TimerSession))
    schema_cols = set(_schema_columns("timer_session"))
    msg = "cutoff_by_max_duration 缺失，检查是否在错误分支上运行或有人误删"
    assert "cutoff_by_max_duration" in model_cols, msg
    assert "cutoff_by_max_duration" in schema_cols, msg
    assert "cutoff_by_max_duration" not in (model_cols - schema_cols), msg
    assert "cutoff_by_max_duration" not in (schema_cols - model_cols), msg
