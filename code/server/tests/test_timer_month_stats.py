"""TMR-08 月度统计自测：窗口过滤、跨年边界、签到天数、缺省当月、非法/空参数。"""

from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo

import pytest

from app.extensions import db
from app.modules.timer.models import TimerSession, TimerCheckin, TimerMode, TimerStatus, _utcnow

TZ = ZoneInfo("Asia/Shanghai")


def _headers(token):
    return {
        "X-Client-Timezone": "Asia/Shanghai",
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
    }


def _local(y, m, d, h=0, minute=0):
    return datetime(y, m, d, h, minute, tzinfo=TZ)


def _add_session(app, status, end_at, duration_sec):
    """落库一条指定状态和 end_at 的会话。"""
    with app.app_context():
        s = TimerSession(
            user_id=1,
            mode=TimerMode.FOCUS,
            subject_tag="未分类",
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


def _add_checkin(app, checkin_date):
    with app.app_context():
        db.session.add(TimerCheckin(user_id=1, checkin_date=checkin_date, streak=1, total_days=1))
        db.session.commit()


def test_month_stats_empty(client, token):
    """无任何数据 → 四字段全 0。"""
    resp = client.get("/api/v1/timer/stats/month?month=2025-06", headers=_headers(token))
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data == {
        "month_duration_sec": 0,
        "session_count": 0,
        "valid_session_count": 0,
        "month_checkin_days": 0,
    }


def test_month_stats_only_completed_in_range(client, token, app):
    """12 月仅统计 completed；aborted 与 11 月 completed 不计入。"""
    _add_session(app, TimerStatus.COMPLETED, _local(2026, 12, 2, 9, 0), 1200)
    _add_session(app, TimerStatus.COMPLETED, _local(2026, 12, 3, 10, 0), 30)
    _add_session(app, TimerStatus.ABORTED, _local(2026, 12, 4, 11, 0), 600)
    _add_session(app, TimerStatus.COMPLETED, _local(2026, 11, 15, 9, 0), 900)

    data = client.get("/api/v1/timer/stats/month?month=2026-12", headers=_headers(token)).get_json()["data"]
    assert data["month_duration_sec"] == 1230
    assert data["session_count"] == 2
    assert data["valid_session_count"] == 1
    assert data["month_checkin_days"] == 0


def test_month_stats_boundary_cross_year(client, token, app):
    """跨年边界：12/31 23:55 属 12 月，1/1 00:05 属 1 月。"""
    _add_session(app, TimerStatus.COMPLETED, _local(2026, 12, 31, 23, 55), 600)
    _add_session(app, TimerStatus.COMPLETED, _local(2027, 1, 1, 0, 5), 600)

    dec = client.get("/api/v1/timer/stats/month?month=2026-12", headers=_headers(token)).get_json()["data"]
    assert dec["session_count"] == 1
    assert dec["month_duration_sec"] == 600

    jan = client.get("/api/v1/timer/stats/month?month=2027-01", headers=_headers(token)).get_json()["data"]
    assert jan["session_count"] == 1
    assert jan["month_duration_sec"] == 600


def test_month_stats_checkin_days(client, token, app):
    """12 月 3 天签到 + 11 月 2 天签到 → 12 月签到天数 3。"""
    for d in (1, 5, 20):
        _add_checkin(app, date(2026, 12, d))
    for d in (10, 11):
        _add_checkin(app, date(2026, 11, d))

    data = client.get("/api/v1/timer/stats/month?month=2026-12", headers=_headers(token)).get_json()["data"]
    assert data["month_checkin_days"] == 3


def test_month_stats_default_current_month(client, token, app):
    """不传 month → 用当前本地月，落在当月的会话计入。"""
    now_local = _utcnow().astimezone(TZ)
    _add_session(app, TimerStatus.COMPLETED, now_local, 600)

    resp = client.get("/api/v1/timer/stats/month", headers=_headers(token))
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["session_count"] >= 1


@pytest.mark.parametrize("month", ["2026-13", "abc", "2026-1"])
def test_month_stats_invalid_month(client, token, month):
    """非法 month 一律 422。"""
    resp = client.get(f"/api/v1/timer/stats/month?month={month}", headers=_headers(token))
    assert resp.status_code == 422
    assert resp.get_json()["error"]["code"] == "VALIDATION_ERROR"


def test_month_stats_empty_param_treated_as_absent(client, token):
    """?month=（空串）→ 当作缺省，返回 200 而非 422。"""
    resp = client.get("/api/v1/timer/stats/month?month=", headers=_headers(token))
    assert resp.status_code == 200
