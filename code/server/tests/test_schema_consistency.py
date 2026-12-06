"""timer 两张表（timer_session / timer_checkin）的模型 DDL 与 schema.sql 一致性测试。"""

import re
from pathlib import Path

from sqlalchemy.dialects import mysql
from sqlalchemy.schema import CreateTable

from app.modules.timer.models import TimerSession, TimerCheckin

# 只有 schema.sql 没有 Model 的表，待各模块 Model 落地后纳入（不要用静默 skip）
SKIPPED_TABLES = [
    "user_account", "user_profile", "user_device",
    "twin_profile", "twin_message",
    "brain_file", "brain_note", "brain_diary", "brain_chunk",
    "solve_session", "wrong_question",
    "palace_room", "palace_item", "palace_skin",
]

# 外键豁免：schema.sql 的 fk_session_user / fk_checkin_user 引用 user_account(id)，
# 但 user_account 无 ORM 模型（account 模块 models.py 是占位注释），模型侧声明 ForeignKey
# 会导致 create_all 报 NoReferencedTableError。故外键以 schema.sql 为准，模型侧不声明，本测试不比较外键。
SCHEMA_PATH = Path(__file__).resolve().parents[1] / "schema.sql"

_CONSTRAINT_WORDS = {"PRIMARY", "UNIQUE", "KEY", "CONSTRAINT", "FOREIGN", "CREATE"}


def _norm(type_str):
    # 字符串族忽略长度：模型 Enum 编译成 ENUM('pomodoro',...) 而 DDL 是 VARCHAR(16)，不忽略会误报；
    # 整型族合并 INT/INTEGER：MySQL 方言把 db.Integer 渲染成 INTEGER，DDL 写的是 INT；
    # DATETIME 忽略精度 (3)；BIGINT / BIGINTUNSIGNED 不做合并：unsigned 是真差异，必须靠模型改 mysql.BIGINT(unsigned=True) 对齐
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
        m = re.match(r"^(\w+)\s+(.+)$", line)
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


def _model_columns(model):
    ddl = str(CreateTable(model.__table__).compile(dialect=mysql.dialect()))
    return _parse_columns(ddl)


def _schema_columns(table_name):
    text = SCHEMA_PATH.read_text(encoding="utf-8")
    pattern = re.compile(
        r"CREATE TABLE IF NOT EXISTS\s+" + re.escape(table_name) + r"\s*\((.*?)\)\s*ENGINE",
        re.IGNORECASE | re.DOTALL,
    )
    m = pattern.search(text)
    assert m, f"schema.sql 未找到表 {table_name}"
    return _parse_columns(m.group(1))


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

    assert not problems, f"{table_name} 模型与 schema.sql 不一致:\n" + "\n".join(problems)


def test_timer_session_consistency():
    _assert_consistent("timer_session", TimerSession)


def test_timer_checkin_consistency():
    _assert_consistent("timer_checkin", TimerCheckin)


def test_cutoff_by_max_duration_present_both_sides():
    model_cols = set(_model_columns(TimerSession))
    schema_cols = set(_schema_columns("timer_session"))
    msg = "cutoff_by_max_duration 缺失，检查是否在错误分支上运行或有人误删"
    assert "cutoff_by_max_duration" in model_cols, msg
    assert "cutoff_by_max_duration" in schema_cols, msg
    assert "cutoff_by_max_duration" not in (model_cols - schema_cols), msg
    assert "cutoff_by_max_duration" not in (schema_cols - model_cols), msg
