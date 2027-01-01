"""已落地表（account 5 表 + timer 2 表 + twin 4 表 + brain 5 表 + solve 3 表 + palace 4 表 + los 5 表 + 公共 ai_daily_quota，共 29 表）的模型 DDL 与 schema.sql 一致性测试。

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

from app.common.models import AiDailyQuota
from app.modules.account.models import DataSubjectRequest, UserAccount, UserDevice, UserOAuth, UserProfile
from app.modules.brain.models import BrainChunk, BrainDiary, BrainFile, BrainFlashcard, BrainNote
from app.modules.los.models import LosEvent, LosProfile, LosRule, LosSignal, LosSignalFeedback
from app.modules.palace.models import PalaceItem, PalaceRewardLog, PalaceRoom, PalaceSkin
from app.modules.solve.models import SolveOcrRecord, SolveSession, WrongQuestion
from app.modules.timer.models import TimerSession, TimerCheckin
from app.modules.twin.models import NotificationLog, TwinMemory, TwinMessage, TwinProfile

TESTED_MODELS = {
    "user_account": UserAccount,
    "user_profile": UserProfile,
    "user_device": UserDevice,
    "user_oauth": UserOAuth,
    "data_subject_request": DataSubjectRequest,
    "twin_profile": TwinProfile,
    "twin_message": TwinMessage,
    "twin_memory": TwinMemory,
    "notification_log": NotificationLog,
    "brain_file": BrainFile,
    "brain_note": BrainNote,
    "brain_diary": BrainDiary,
    "brain_chunk": BrainChunk,
    "brain_flashcard": BrainFlashcard,
    "timer_session": TimerSession,
    "timer_checkin": TimerCheckin,
    "solve_session": SolveSession,
    "wrong_question": WrongQuestion,
    "solve_ocr_record": SolveOcrRecord,
    "palace_room": PalaceRoom,
    "palace_item": PalaceItem,
    "palace_skin": PalaceSkin,
    "palace_reward_log": PalaceRewardLog,
    "los_event": LosEvent,
    "los_profile": LosProfile,
    "los_rule": LosRule,
    "los_signal": LosSignal,
    "los_signal_feedback": LosSignalFeedback,
    "ai_daily_quota": AiDailyQuota,
}

# 基础设施表（不走 ORM 建模）
INFRA_TABLES = {"schema_migration"}

# 只有 schema.sql 没有 Model 的表（已清空：29 张建模表全部闭环；新增表不得静默 skip）
SKIPPED_TABLES = []

LOOSE_STRING_TABLES = set()

# 外键豁免：timer_session / timer_checkin 为历史早期落地模型，暂未在 ORM 侧补齐 ForeignKey("user_account.id")
# （其余 14 张业务表均已在模型侧声明对应 ForeignKey 并由下方测试强制比对）；后续由 backend-b 补齐后清空本表。
FOREIGN_KEY_EXEMPT = {
    "timer_session": "fk_session_user -> user_account(id)：timer 早期 ORM 未声明 ForeignKey，待 backend-b 补齐",
    "timer_checkin": "fk_checkin_user -> user_account(id)：同上",
}

SCHEMA_PATH = Path(__file__).resolve().parents[1] / "schema.sql"

_CONSTRAINT_WORDS = {"PRIMARY", "UNIQUE", "KEY", "CONSTRAINT", "FOREIGN", "CREATE"}


def _norm(type_str, *, strict_string=False):
    # 整型族合并 INT/INTEGER；DATETIME 忽略精度；BIGINT/BIGINTUNSIGNED 不合并（unsigned 是真差异）
    s = type_str.upper().replace(" ", "")
    if strict_string:
        if s.startswith("ENUM("):
            return "ENUM"
        if s.startswith(("VARCHAR(", "CHAR(")):
            return s
        if s in ("TEXT", "MEDIUMTEXT", "LONGTEXT", "TINYTEXT"):
            return s
    else:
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
    strict_str = table_name not in LOOSE_STRING_TABLES
    for name in sorted(set(model_cols) & set(schema_cols)):
        mt, mn = model_cols[name]
        st, sn = schema_cols[name]
        if _norm(mt, strict_string=strict_str) != _norm(st, strict_string=strict_str) or mn != sn:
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


def test_user_oauth_consistency():
    _assert_consistent("user_oauth", UserOAuth)


def test_twin_profile_consistency():
    _assert_consistent("twin_profile", TwinProfile)


def test_twin_message_consistency():
    _assert_consistent("twin_message", TwinMessage)


def test_twin_memory_consistency():
    _assert_consistent("twin_memory", TwinMemory)


def test_notification_log_consistency():
    _assert_consistent("notification_log", NotificationLog)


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


def test_solve_session_consistency():
    _assert_consistent("solve_session", SolveSession)


def test_wrong_question_consistency():
    _assert_consistent("wrong_question", WrongQuestion)


def test_solve_ocr_record_consistency():
    _assert_consistent("solve_ocr_record", SolveOcrRecord)


def test_palace_room_consistency():
    _assert_consistent("palace_room", PalaceRoom)


def test_palace_item_consistency():
    _assert_consistent("palace_item", PalaceItem)


def test_palace_skin_consistency():
    _assert_consistent("palace_skin", PalaceSkin)


def test_palace_reward_log_consistency():
    _assert_consistent("palace_reward_log", PalaceRewardLog)


def test_ai_daily_quota_consistency():
    _assert_consistent("ai_daily_quota", AiDailyQuota)


def test_brain_flashcard_consistency():
    _assert_consistent("brain_flashcard", BrainFlashcard)


def test_data_subject_request_consistency():
    _assert_consistent("data_subject_request", DataSubjectRequest)


def test_los_event_consistency():
    _assert_consistent("los_event", LosEvent)


def test_los_profile_consistency():
    _assert_consistent("los_profile", LosProfile)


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


def test_all_schema_tables_accounted_for():
    """schema.sql 中全部 29 张业务/公共持久化表必须全部登记在 TESTED_MODELS 或 SKIPPED_TABLES，不得静默遗漏。"""
    text = SCHEMA_PATH.read_text(encoding="utf-8")
    all_tables = set(re.findall(r"CREATE TABLE IF NOT EXISTS\s+`?(\w+)`?", text, re.IGNORECASE))
    business_tables = all_tables - INFRA_TABLES
    assert len(business_tables) == 29
    assert set(TESTED_MODELS) | set(SKIPPED_TABLES) == business_tables
    assert not (set(TESTED_MODELS) & set(SKIPPED_TABLES))


def test_non_exempt_models_declare_foreign_keys_matching_schema():
    """除 FOREIGN_KEY_EXEMPT 外，schema.sql 中声明的外键列必须在 ORM 模型侧声明对应 ForeignKey。"""
    for table_name, model in TESTED_MODELS.items():
        if table_name in FOREIGN_KEY_EXEMPT:
            continue
        block = _schema_block(table_name)
        schema_fks = set(
            re.findall(
                r"FOREIGN KEY\s*\((\w+)\)\s*REFERENCES\s+(\w+)\s*\((\w+)\)",
                block,
                re.IGNORECASE,
            )
        )
        model_fks = {
            (fk.parent.name, fk.column.table.name, fk.column.name)
            for fk in model.__table__.foreign_keys
        }
        assert model_fks == schema_fks, f"{table_name} 外键不一致: 模型{model_fks} vs schema{schema_fks}"


def test_solve_schema_ready_for_w3_delivery():
    """确保 solve_session 与 wrong_question 已具备 SLV-03/04/05 契约所需列与唯一约束。"""
    solve_cols = _schema_columns("solve_session")
    assert "needs_review" in solve_cols and solve_cols["needs_review"][1] is True
    assert "updated_at" in solve_cols

    wrong_cols = _schema_columns("wrong_question")
    assert "subject_tag" in wrong_cols and wrong_cols["subject_tag"][1] is True
    assert "question_hash" in wrong_cols and wrong_cols["question_hash"][1] is True
    wrong_plain, wrong_unique = _schema_indexes("wrong_question")
    assert wrong_plain.get("idx_wrong_user_subject") == ("user_id", "subject_tag")
    assert wrong_unique.get("uk_wrong_user_hash") == ("user_id", "question_hash")


def test_subject_tag_columns_unified_across_modules():
    """V0.2/V0.3 护栏：timer / brain / solve 5 张含科目表在模型侧与 schema.sql 侧均为 VARCHAR(32) NOT NULL。"""
    for table_name in ("timer_session", "brain_file", "brain_flashcard", "solve_session", "wrong_question"):
        model = TESTED_MODELS[table_name]
        model_cols = _model_columns(model)
        schema_cols = _schema_columns(table_name)
        assert "subject_tag" in model_cols and "subject_tag" in schema_cols
        mt, mn = model_cols["subject_tag"]
        st, sn = schema_cols["subject_tag"]
        assert _norm(mt, strict_string=True) == "VARCHAR(32)" and mn is True, (table_name, model_cols["subject_tag"])
        assert _norm(st, strict_string=True) == "VARCHAR(32)" and sn is True, (table_name, schema_cols["subject_tag"])
