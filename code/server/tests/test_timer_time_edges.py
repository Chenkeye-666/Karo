"""时间边界测试：跨零点、跨周、跨月、countdown 暂停跨 target、finalize 幂等。"""

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.extensions import db
from app.modules.timer import repository as repo
from app.modules.timer import service
from app.modules.timer.models import TimerCheckin, TimerMode, TimerSession, TimerStatus

TZ_SHANGHAI = ZoneInfo("Asia/Shanghai")
TZ_NEW_YORK = ZoneInfo("America/New_York")


def _utc(y, m, d, hh=0, mm=0, ss=0):
    return datetime(y, m, d, hh, mm, ss, tzinfo=timezone.utc)


def _insert_session(app, **kwargs):
    defaults = dict(
        user_id=1,
        mode=TimerMode.FOCUS,
        subject_tag="未分类",
        status=TimerStatus.ONGOING,
        start_at=_utc(2026, 1, 1, 10),
        target_end_at=None,
        paused_at=None,
        paused_sec=0,
        duration_sec=None,
        planned_sec=None,
        interrupted=False,
        cutoff_by_max_duration=False,
        interrupt_count=0,
    )
    defaults.update(kwargs)
    with app.app_context():
        s = TimerSession(**defaults)
        db.session.add(s)
        db.session.commit()
        return s.id


def _insert_completed(app, start_at, end_at, duration_sec):
    return _insert_session(
        app,
        status=TimerStatus.COMPLETED,
        start_at=start_at,
        end_at=end_at,
        duration_sec=duration_sec,
    )


@pytest.mark.parametrize(
    "tz_name, expect_date",
    [
        ("Asia/Shanghai", date(2026, 1, 2)),
        ("America/New_York", date(2026, 1, 1)),
    ],
)
def test_complete_checkin_cross_midnight(app, monkeypatch, tz_name, expect_date):
    fixed_now = _utc(2026, 1, 1, 16, 0, 30)   # 上海 1/2 00:00:30（刚跨零点），纽约 1/1 11:00:30（未跨）
    monkeypatch.setattr(service, "_utcnow", lambda: fixed_now)
    sid = _insert_session(app, start_at=fixed_now - timedelta(seconds=120))

    with app.app_context():
        session, server_time, checkin = service.complete_session(1, sid, {}, ZoneInfo(tz_name))

    assert checkin is not None
    assert checkin["checkin_date"] == expect_date


def test_week_duration_only_this_week(app, monkeypatch):
    tz = TZ_SHANGHAI
    now = _utc(2026, 1, 8, 4)  # 上海 1/8 12:00 周四
    monkeypatch.setattr(service, "_utcnow", lambda: now)

    _insert_completed(app, _utc(2026, 1, 7, 3), _utc(2026, 1, 7, 4), 1000)  # 本周三
    _insert_completed(app, _utc(2026, 1, 3, 3), _utc(2026, 1, 3, 4), 5000)  # 上周六

    with app.app_context():
        stats = service.get_stats(1, {"range": "week"}, tz)
    assert stats["week_duration_sec"] == 1000


def test_month_stats_month_boundary(app):
    tz = TZ_SHANGHAI
    _insert_completed(app, _utc(2026, 1, 15, 3), _utc(2026, 1, 15, 4), 3600)  # 1月
    _insert_completed(app, _utc(2026, 2, 1, 3), _utc(2026, 2, 1, 4), 7200)  # 2月（排除）
    _insert_completed(app, _utc(2026, 1, 31, 3), _utc(2026, 1, 31, 4), 60)  # 1月
    # 上海 2/1 00:00:30 完成 —— 已落入 2 月，必须被 1 月统计排除（卡月界那一秒）
    _insert_completed(app, _utc(2026, 1, 31, 15, 59, 30), _utc(2026, 1, 31, 16, 0, 30), 60)

    with app.app_context():
        stats = service.get_month_stats(1, {"month": "2026-01"}, tz)
    assert stats["month_duration_sec"] == 3600 + 60
    assert stats["session_count"] == 2


def test_countdown_pause_cross_target_duration(app, monkeypatch):
    tz = TZ_SHANGHAI
    target = _utc(2026, 1, 1, 11)
    clock = {"now": _utc(2026, 1, 1, 10)}
    monkeypatch.setattr(service, "_utcnow", lambda: clock["now"])

    with app.app_context():
        s = service.create_session(1, {"mode": "countdown", "target_end_at": target}, tz)
        sid = s.id

        clock["now"] = _utc(2026, 1, 1, 10, 30)
        service.update_session(1, sid, {"action": "pause"}, tz)

        clock["now"] = _utc(2026, 1, 1, 12)
        service.update_session(1, sid, {"action": "resume"}, tz)

        session = db.session.get(TimerSession, sid)
        assert session.status == TimerStatus.COMPLETED
        assert session.duration_sec == 1800
        assert session.duration_sec > 0


def test_finalize_twice_rowcount(app):
    sid = _insert_session(app, start_at=_utc(2026, 1, 1, 10))
    now = _utc(2026, 1, 1, 10, 2)

    with app.app_context():
        r1 = repo.finalize_session(1, sid, TimerStatus.COMPLETED, now, 0, 120, False, now)
        assert r1 == 1
        r2 = repo.finalize_session(1, sid, TimerStatus.COMPLETED, now, 0, 120, False, now)
        assert r2 == 0


def test_settle_twice_no_duplicate_checkin(app, monkeypatch):
    """竞态：读到会话后、结算前已被别人结算 → 返回 None，不抛 500，签到不重复。"""
    sid = _insert_session(
        app,
        mode=TimerMode.COUNTDOWN,
        start_at=_utc(2026, 1, 1, 10),
        target_end_at=_utc(2026, 1, 1, 11),
    )
    now = _utc(2026, 1, 1, 11, 30)
    monkeypatch.setattr(service, "_utcnow", lambda: now)

    with app.app_context():
        assert service.settle_expired(1, TZ_SHANGHAI) is not None      # 正常结算一次

        # 强行让查询再次返回这条（此时已 completed），触发 rowcount==0 分支
        monkeypatch.setattr(
            repo, "get_expired_countdown",
            lambda user_id, n: db.session.get(TimerSession, sid),
        )
        assert service.settle_expired(1, TZ_SHANGHAI) is None          # 不抛异常
        assert TimerCheckin.query.filter_by(user_id=1).count() == 1    # 签到没重复
