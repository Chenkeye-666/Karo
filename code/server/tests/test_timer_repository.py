"""timer repository 下沉后的数据访问分支自测 + service 结构守卫。"""

from datetime import datetime, timedelta, timezone, date
from pathlib import Path

from app.extensions import db
from app.modules.timer import repository as repo
from app.modules.timer.models import TimerSession, TimerCheckin, TimerMode, TimerStatus

SERVICE_PATH = Path(__file__).resolve().parents[1] / "app" / "modules" / "timer" / "service.py"

TZ = timezone.utc


def _add_session(app, status, end_at, duration_sec, subject_tag="未分类", user_id=1):
    with app.app_context():
        s = TimerSession(
            user_id=user_id,
            mode=TimerMode.FOCUS,
            subject_tag=subject_tag,
            status=status,
            start_at=end_at - timedelta(seconds=duration_sec),
            end_at=end_at,
            target_end_at=None,
            paused_at=None,
            paused_sec=0,
            duration_sec=duration_sec,
            interrupted=False,
            cutoff_by_max_duration=False,
            interrupt_count=0,
        )
        db.session.add(s)
        db.session.commit()
        return s.id


def test_sum_completed_duration_empty_returns_zero(app):
    """无数据时返回 0，不是 None。"""
    start = datetime(2026, 1, 1, tzinfo=TZ)
    end = datetime(2026, 2, 1, tzinfo=TZ)
    with app.app_context():
        result = repo.sum_completed_duration(1, start, end)
        assert result == 0
        assert result is not None


def test_count_completed_min_duration_differs(app):
    """min_duration=60 与不传，计数不同。"""
    start = datetime(2026, 1, 1, tzinfo=TZ)
    end = datetime(2026, 2, 1, tzinfo=TZ)
    mid = datetime(2026, 1, 15, 12, 0, tzinfo=TZ)
    _add_session(app, TimerStatus.COMPLETED, mid, 120)
    _add_session(app, TimerStatus.COMPLETED, mid, 30)
    with app.app_context():
        assert repo.count_completed(1, start, end) == 2
        assert repo.count_completed(1, start, end, 60) == 1


def test_get_prev_checkin_missing_returns_none(app):
    """传不存在的日期返回 None。"""
    with app.app_context():
        assert repo.get_prev_checkin(1, date(2026, 1, 1)) is None


def test_list_timer_sessions_subject_filter_total(app):
    """subject_tag 筛选后，total 只算筛选结果。"""
    mid = datetime(2026, 1, 15, 12, 0, tzinfo=TZ)
    _add_session(app, TimerStatus.COMPLETED, mid, 120, subject_tag="高数")
    _add_session(app, TimerStatus.COMPLETED, mid, 120, subject_tag="英语")
    with app.app_context():
        items, total = repo.list_timer_sessions(1, 20, subject_tag="高数")
        assert total == 1
        assert len(items) == 1
        assert items[0].subject_tag == "高数"


def test_has_active_session_only_completed_false(app):
    """只有 completed 会话时返回 False。"""
    mid = datetime(2026, 1, 15, 12, 0, tzinfo=TZ)
    _add_session(app, TimerStatus.COMPLETED, mid, 120)
    with app.app_context():
        assert repo.has_active_session(1) is False


def test_service_has_no_data_access():
    """结构守卫：service.py 不得出现数据访问代码（ast 解析，注释/字符串不误伤）。"""
    import ast

    source = SERVICE_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source)
    violations = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "query":
            violations.append(f".query (line {node.lineno})")
        elif isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Attribute) and f.attr in ("add", "delete") and isinstance(f.value, ast.Attribute) and f.value.attr == "session":
                violations.append(f"db.session.{f.attr}( (line {node.lineno})")
            elif isinstance(f, ast.Name) and f.id in ("TimerSession", "TimerCheckin"):
                violations.append(f"{f.id}( (line {node.lineno})")
    assert not violations, "service 层出现数据访问代码，请下沉到 repository: " + ", ".join(violations)
