import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import create_app  # noqa: E402
from app.common.auth import create_token  # noqa: E402
from app.config import TestingConfig  # noqa: E402
from app.extensions import db  # noqa: E402
from sqlalchemy import text  # noqa: E402

TZ_HEADER = {"X-Client-Timezone": "Asia/Shanghai"}

# 76 端点契约（唯一清单，71 done / 5 todo）：module / method / rule / 功能编号 / 负责人 / Sprint / 规格书章节 / 是否公开 / 状态（todo=未实现，done=已实现）
ENDPOINTS = [
    ("account", "POST", "/api/v1/account/otp/send", "ACC-01", "B", "W1", "§1 ACC-01", True, "done"),
    ("account", "POST", "/api/v1/account/login", "ACC-01", "B", "W1", "§1 ACC-01", True, "done"),
    ("account", "POST", "/api/v1/account/wechat/login", "ACC-02", "B", "W5", "§1 ACC-02", True, "done"),
    ("account", "GET", "/api/v1/account/me", "ACC-03", "B", "W1", "§1 ACC-03", False, "done"),
    ("account", "PATCH", "/api/v1/account/me", "ACC-03", "B", "W1", "§1 ACC-03", False, "done"),
    ("account", "GET", "/api/v1/account/profile", "ACC-06", "B", "W2", "§1 ACC-06", False, "done"),
    ("account", "PUT", "/api/v1/account/privacy", "ACC-06", "B", "W2", "§1 ACC-06", False, "done"),
    ("account", "POST", "/api/v1/account/questionnaire", "ACC-04", "B", "W2", "§1 ACC-04", False, "done"),
    ("account", "GET", "/api/v1/account/devices", "ACC-07", "B", "W2", "§1 ACC-07", False, "done"),
    ("account", "DELETE", "/api/v1/account/devices/<int:device_id>", "ACC-07", "B", "W5", "§1 ACC-07", False, "done"),
    ("account", "POST", "/api/v1/account/data-export", "ACC-08", "B", "V0.3", "§1 ACC-08", False, "done"),
    ("account", "GET", "/api/v1/account/data-requests", "ACC-08", "B", "V0.3", "§1 ACC-08", False, "done"),
    ("account", "POST", "/api/v1/account/delete-request", "ACC-08", "B", "V0.3", "§1 ACC-08", False, "done"),
    ("account", "POST", "/api/v1/account/delete-request/cancel", "ACC-08", "B", "V0.3", "§1 ACC-08", False, "done"),
    ("timer", "POST", "/api/v1/timer/sessions", "TMR-01", "C", "W1", "§2 TMR-01", False, "done"),
    ("timer", "PATCH", "/api/v1/timer/sessions/<int:session_id>", "TMR-01", "C", "W1", "§2 TMR-01", False, "done"),
    ("timer", "POST", "/api/v1/timer/sessions/<int:session_id>/complete", "TMR-07", "C", "W1", "§2 TMR-07", False, "done"),
    ("timer", "POST", "/api/v1/timer/sessions/<int:session_id>/abort", "TMR-02", "C", "W1", "§2 TMR-01", False, "done"),
    ("timer", "GET", "/api/v1/timer/sessions/active", "TMR-08", "C", "W1", "§2 TMR-08", False, "done"),
    ("timer", "GET", "/api/v1/timer/sessions", "TMR-08", "C", "W1", "§2 TMR-08", False, "done"),
    ("timer", "GET", "/api/v1/timer/stats", "TMR-08", "C", "W1", "§2 TMR-08", False, "done"),
    ("timer", "POST", "/api/v1/timer/sessions/<int:session_id>/interrupt", "TMR-05", "C", "W2", "§2 TMR-05", False, "done"),
    ("timer", "GET", "/api/v1/timer/stats/month", "TMR-08", "C", "W2", "§2 TMR-08", False, "done"),
    ("twin", "POST", "/api/v1/twin/config", "TWN-02", "B", "W3", "§3 TWN-02", False, "done"),
    ("twin", "GET", "/api/v1/twin/profile", "TWN-07", "B", "W3", "§3 TWN-07", False, "done"),
    ("twin", "GET", "/api/v1/twin/messages", "TWN-08", "B", "W3", "§3 TWN-08", False, "done"),
    ("twin", "POST", "/api/v1/twin/messages", "TWN-03", "B", "W3", "§3 TWN-03", False, "done"),
    ("twin", "POST", "/api/v1/twin/memory/search", "TWN-04", "B", "V0.3", "§3 TWN-04", False, "done"),
    ("twin", "GET", "/api/v1/twin/memories", "TWN-04", "B", "V0.3", "§3 TWN-04", False, "done"),
    ("twin", "DELETE", "/api/v1/twin/memories/<int:memory_id>", "TWN-04", "B", "V0.3", "§3 TWN-04", False, "done"),
    ("twin", "GET", "/api/v1/twin/proactive", "TWN-06", "B", "V0.3", "§3 TWN-06", False, "done"),
    ("twin", "POST", "/api/v1/twin/intimacy", "TWN-07", "B", "W3", "§3 TWN-07", False, "done"),
    ("twin", "GET", "/api/v1/twin/mood", "TWN-05", "B", "W7", "§3 TWN-05", False, "done"),
    ("brain", "POST", "/api/v1/brain/files", "BRN-01", "B", "W4", "§4 BRN-01", False, "done"),
    ("brain", "GET", "/api/v1/brain/files", "BRN-05", "B", "W4", "§4 BRN-05", False, "done"),
    ("brain", "GET", "/api/v1/brain/files/<int:file_id>", "BRN-01", "B", "W4", "§4 BRN-01", False, "done"),
    ("brain", "DELETE", "/api/v1/brain/files/<int:file_id>", "BRN-06", "B", "W7", "§4 BRN-06", False, "done"),
    ("brain", "POST", "/api/v1/brain/notes", "BRN-02", "B", "W4", "§4 BRN-02", False, "done"),
    ("brain", "GET", "/api/v1/brain/notes", "BRN-02", "B", "W7", "§4 BRN-02", False, "done"),
    ("brain", "GET", "/api/v1/brain/notes/<int:note_id>", "BRN-02", "B", "W4", "§4 BRN-02", False, "done"),
    ("brain", "PATCH", "/api/v1/brain/notes/<int:note_id>", "BRN-06", "B", "W7", "§4 BRN-06", False, "done"),
    ("brain", "DELETE", "/api/v1/brain/notes/<int:note_id>", "BRN-06", "B", "W7", "§4 BRN-06", False, "done"),
    ("brain", "POST", "/api/v1/brain/diaries", "BRN-03", "B", "W4", "§4 BRN-03", False, "done"),
    ("brain", "GET", "/api/v1/brain/diaries", "BRN-03", "B", "W4", "§4 BRN-03", False, "done"),
    ("brain", "POST", "/api/v1/brain/chat", "BRN-04", "B", "W6", "§4 BRN-04", False, "done"),
    ("brain", "POST", "/api/v1/brain/flashcards", "BRN-08", "B", "V0.3", "§4 BRN-08", False, "done"),
    ("brain", "GET", "/api/v1/brain/flashcards", "BRN-08", "B", "V0.3", "§4 BRN-08", False, "done"),
    ("brain", "POST", "/api/v1/brain/flashcards/<int:card_id>/review", "BRN-08", "B", "V0.3", "§4 BRN-08", False, "done"),
    ("brain", "DELETE", "/api/v1/brain/flashcards/<int:card_id>", "BRN-08", "B", "V0.3", "§4 BRN-08", False, "done"),
    ("solve", "POST", "/api/v1/solve/ocr", "SLV-01", "C", "W3", "§5 SLV-01", False, "done"),
    ("solve", "POST", "/api/v1/solve/sessions", "SLV-03", "C", "W3", "§5 SLV-03", False, "done"),
    ("solve", "GET", "/api/v1/solve/sessions/<int:session_id>", "SLV-03", "C", "W3", "§5 SLV-03", False, "done"),
    ("solve", "GET", "/api/v1/solve/sessions", "SLV-06", "C", "W5", "§5 SLV-06", False, "done"),
    ("solve", "POST", "/api/v1/solve/wrongs", "SLV-04", "C", "W3", "§5 SLV-04", False, "done"),
    ("solve", "GET", "/api/v1/solve/wrongs", "SLV-05", "C", "W3", "§5 SLV-05", False, "done"),
    ("solve", "PATCH", "/api/v1/solve/wrongs/<int:wrong_id>", "SLV-05", "C", "W3", "§5 SLV-05", False, "done"),
    ("solve", "DELETE", "/api/v1/solve/wrongs/<int:wrong_id>", "SLV-05", "C", "W3", "§5 SLV-05", False, "done"),
    ("solve", "POST", "/api/v1/solve/hints", "SLV-07", "C", "W6", "§5 SLV-07", False, "done"),
    ("solve", "POST", "/api/v1/solve/variants", "SLV-08", "C", "V0.3", "§5 SLV-08", False, "done"),
    ("palace", "GET", "/api/v1/palace/room", "PLS-01", "C", "W4", "§6 PLS-01", False, "done"),
    ("palace", "POST", "/api/v1/palace/items", "PLS-02", "C", "W4", "§6 PLS-02", False, "done"),
    ("palace", "PATCH", "/api/v1/palace/items/<int:item_id>", "PLS-05", "C", "W4", "§6 PLS-05", False, "done"),
    ("palace", "DELETE", "/api/v1/palace/items/<int:item_id>", "PLS-05", "C", "W4", "§6 PLS-05", False, "done"),
    ("palace", "POST", "/api/v1/palace/items/<int:item_id>/link", "PLS-03", "C", "W4", "§6 PLS-03", False, "done"),
    ("palace", "POST", "/api/v1/palace/items/<int:item_id>/review", "PLS-04", "C", "W4", "§6 PLS-04", False, "done"),
    ("palace", "GET", "/api/v1/palace/items", "PLS-05", "C", "W4", "§6 PLS-05", False, "done"),
    ("palace", "GET", "/api/v1/palace/rewards", "PLS-06", "C", "W7", "§6 PLS-06", False, "done"),
    ("palace", "PATCH", "/api/v1/palace/room", "PLS-07", "C", "W7", "§6 PLS-07", False, "done"),
    ("los", "POST", "/api/v1/los/events", "LOS-01", "B", "V0.3", "§7 LOS-01", False, "done"),
    ("los", "GET", "/api/v1/los/profile", "LOS-02", "B", "V0.3", "§7 LOS-02", False, "done"),
    ("los", "POST", "/api/v1/los/profile/rebuild", "LOS-02", "B", "V0.3", "§7 LOS-02", False, "done"),
    ("los", "GET", "/api/v1/los/rules", "LOS-03", "B", "V1.0", "§7 LOS-03", False, "done"),
    ("los", "POST", "/api/v1/los/decisions/evaluate", "LOS-04", "B", "V1.0", "§7 LOS-04", False, "done"),
    ("los", "GET", "/api/v1/los/signals", "LOS-05", "B", "V1.0", "§7 LOS-05", False, "done"),
    ("los", "POST", "/api/v1/los/signals/<int:signal_id>/feedback", "LOS-06", "B", "V1.0", "§7 LOS-06", False, "done"),
    ("los", "GET", "/api/v1/los/stats", "LOS-06", "B", "V1.0", "§7 LOS-06", False, "done"),
]


@pytest.fixture()
def app():
    return create_app(TestingConfig)


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def token(app):
    with app.app_context():
        return create_token(1)


# MySQL（CI 直连库）用例前需要清空的业务表；schema_migration 不在其中，保持迁移状态。
MYSQL_WIPE_TABLES = (
    "ai_daily_quota",
    "brain_chunk", "brain_diary", "brain_file", "brain_flashcard", "brain_note",
    "data_subject_request",
    "los_signal_feedback", "los_signal", "los_rule", "los_event", "los_profile",
    "palace_item", "palace_reward_log", "palace_room", "palace_skin",
    "solve_ocr_record", "solve_session", "timer_checkin", "timer_session",
    "notification_log", "twin_memory", "twin_message", "twin_profile",
    "user_oauth", "user_device", "user_profile", "user_account", "wrong_question",
)


@pytest.fixture(autouse=True)
def _clean_db(app, request):
    """用例前清库：sqlite 内存库每次 create_all 已隔离；MySQL（CI）由 schema.sql 建表且带外键，需整库清空以保证用例可重复。
    timer 用例与 test_auth 的签名/请求固定为 user 1，且 timer 表对 user_account 有外键，故仅这两类补种 user 1；
    account 用例会统计全表用户数，不为它造行。"""
    db_url = app.config["SQLALCHEMY_DATABASE_URI"]
    module = getattr(request.node, "module", None)
    module_name = getattr(module, "__name__", "")
    need_user1 = "timer" in module_name or module_name == "test_auth" or "palace" in module_name
    with app.app_context():
        if db_url.startswith("sqlite"):
            if need_user1:
                from app.modules.account.models import UserAccount  # 延迟导入，避免顶层循环
                if db.session.get(UserAccount, 1) is None:
                    db.session.add(UserAccount(id=1, phone="13800000000", status="active"))
                    db.session.commit()
        else:
            db.session.execute(text("SET FOREIGN_KEY_CHECKS=0"))
            for table in MYSQL_WIPE_TABLES:
                db.session.execute(text(f"DELETE FROM {table}"))
            db.session.execute(text("SET FOREIGN_KEY_CHECKS=1"))
            if need_user1:
                db.session.execute(text(
                    "INSERT INTO user_account (id, phone) VALUES (1, '13800000000')"
                ))
            db.session.commit()
    yield
    with app.app_context():
        db.session.remove()


@pytest.fixture()
def other_user(app):
    """确保 user_account 存在 id=2；SQLite 内存库同样需要（跨用户用例要用 other_token 真实建会话）。"""
    db_url = app.config["SQLALCHEMY_DATABASE_URI"]
    if db_url.startswith("sqlite"):
        with app.app_context():
            from app.modules.account.models import UserAccount
            if db.session.get(UserAccount, 2) is None:
                db.session.add(UserAccount(id=2, phone="13800000002", status="active"))
                db.session.commit()
    else:
        with app.app_context():
            db.session.execute(text(
                "INSERT INTO user_account (id, phone) VALUES (2, '13800000002') "
                "ON DUPLICATE KEY UPDATE id = id"
            ))
            db.session.commit()
    yield
    if not db_url.startswith("sqlite"):
        with app.app_context():
            for child_table in (
                "brain_chunk",
                "brain_diary",
                "brain_file",
                "brain_flashcard",
                "brain_note",
                "data_subject_request",
                "los_signal_feedback",
                "los_signal",
                "los_event",
                "los_profile",
                "palace_item",
                "palace_reward_log",
                "palace_room",
                "wrong_question",
                "solve_ocr_record",
                "solve_session",
                "timer_checkin",
                "timer_session",
                "notification_log",
                "twin_memory",
                "twin_message",
                "twin_profile",
                "user_oauth",
                "user_device",
                "user_profile",
            ):
                db.session.execute(text(f"DELETE FROM {child_table} WHERE user_id = 2"))
            db.session.execute(text("DELETE FROM user_account WHERE id = 2"))
            db.session.commit()
            db.session.remove()


def auth(token):
    return {**TZ_HEADER, "Authorization": "Bearer " + token}


def url_of(rule):
    """把 /timer/sessions/<int:session_id> 转成可请求的 /timer/sessions/1。"""
    return re.sub(r"<int:\w+>", "1", rule)
