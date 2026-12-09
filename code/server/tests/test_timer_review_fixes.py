"""review 修复测试：iso_utc 恢复、planned_sec 落库、stats range 计数口径。"""

from datetime import datetime, timedelta, time
from zoneinfo import ZoneInfo

from app.extensions import db
from app.modules.timer.models import TimerSession, TimerMode, TimerStatus, _utcnow

TZ_NAME = "Asia/Shanghai"


def _headers(token):
    return {
        "X-Client-Timezone": TZ_NAME,
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
    }


def _add_completed(app, end_at, duration_sec=120):
    with app.app_context():
        s = TimerSession(
            user_id=1,
            mode=TimerMode.FOCUS,
            subject_tag="未分类",
            status=TimerStatus.COMPLETED,
            start_at=end_at - timedelta(seconds=duration_sec),
            end_at=end_at,
            target_end_at=None,
            paused_at=None,
            paused_sec=0,
            duration_sec=duration_sec,
            planned_sec=None,
            interrupted=False,
            cutoff_by_max_duration=False,
            interrupt_count=0,
        )
        db.session.add(s)
        db.session.commit()
        return s.id


def test_iso_utc_importable():
    from app.common.response import iso_utc

    assert iso_utc(None) is None
    assert iso_utc(datetime(2026, 1, 1, 12, 0, 0)).endswith("Z")


def test_planned_sec_persisted(client, token, app):
    resp = client.post("/api/v1/timer/sessions", json={"mode": "pomodoro", "planned_sec": 1500}, headers=_headers(token))
    assert resp.status_code == 201
    data = resp.get_json()["data"]["session"]
    sid = data["id"]
    assert data["planned_sec"] == 1500

    with app.app_context():
        assert db.session.get(TimerSession, sid).planned_sec == 1500


def test_planned_sec_null_for_focus(client, token, app):
    resp = client.post("/api/v1/timer/sessions", json={"mode": "focus"}, headers=_headers(token))
    assert resp.status_code == 201
    sid = resp.get_json()["data"]["session"]["id"]

    with app.app_context():
        assert db.session.get(TimerSession, sid).planned_sec is None


def test_stats_range_week_counts(client, token, app):
    tz = ZoneInfo(TZ_NAME)
    now_local = _utcnow().astimezone(tz)
    today = now_local.date()
    yesterday_noon = datetime.combine(today - timedelta(days=1), time.min, tzinfo=tz) + timedelta(hours=12)

    _add_completed(app, now_local, 120)
    _add_completed(app, yesterday_noon, 120)
    _add_completed(app, yesterday_noon, 120)

    monday = today - timedelta(days=today.weekday())
    expect_today = 1
    expect_week = 1 + (2 if (today - timedelta(days=1)) >= monday else 0)

    today_stats = client.get("/api/v1/timer/stats?range=today", headers=_headers(token)).get_json()["data"]
    assert today_stats["session_count"] == expect_today

    week_stats = client.get("/api/v1/timer/stats?range=week", headers=_headers(token)).get_json()["data"]
    assert week_stats["session_count"] == expect_week
