"""TMR-08 GET /timer/stats 今日/本周统计自测。"""

from datetime import timedelta
from zoneinfo import ZoneInfo

from app.extensions import db
from app.modules.timer.models import TimerSession, TimerCheckin, _utcnow

TZ_NAME = "Asia/Shanghai"


def _headers(token):
    return {
        "X-Client-Timezone": TZ_NAME,
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
    }


def _create(client, token, mode="focus"):
    return client.post("/api/v1/timer/sessions", json={"mode": mode}, headers=_headers(token))


def _backdate_start_at(app, session_id, seconds_ago):
    """把会话 start_at 往前推 seconds_ago 秒，控制 duration_sec。"""
    with app.app_context():
        s = db.session.get(TimerSession, session_id)
        s.start_at = _utcnow() - timedelta(seconds=seconds_ago)
        db.session.commit()


def _complete(client, token, session_id):
    return client.post(
        f"/api/v1/timer/sessions/{session_id}/complete",
        json={},
        headers=_headers(token),
    )


def _stats(client, token):
    return client.get("/api/v1/timer/stats", headers=_headers(token))


def test_stats_empty_returns_zeros(client, token):
    """空数据：六个字段全 0。"""
    data = _stats(client, token).get_json()["data"]
    assert data == {
        "today_duration_sec": 0,
        "session_count": 0,
        "valid_session_count": 0,
        "week_duration_sec": 0,
        "streak": 0,
        "total_checkin_days": 0,
    }


def test_stats_valid_session(client, token, app):
    """今日一条 ≥60s completed：时长计入 today/week，计数与有效计数正确，且触发签到。"""
    sid = _create(client, token).get_json()["data"]["session"]["id"]
    _backdate_start_at(app, sid, 120)
    _complete(client, token, sid)

    data = _stats(client, token).get_json()["data"]
    assert data["session_count"] == 1
    assert data["valid_session_count"] == 1
    assert data["today_duration_sec"] >= 120
    assert data["week_duration_sec"] >= 120
    assert data["streak"] == 1
    assert data["total_checkin_days"] == 1


def test_stats_short_session(client, token, app):
    """今日一条 <60s completed：计数 1、有效计数 0，时长仍计入。"""
    sid = _create(client, token).get_json()["data"]["session"]["id"]
    _backdate_start_at(app, sid, 30)
    _complete(client, token, sid)

    data = _stats(client, token).get_json()["data"]
    assert data["session_count"] == 1
    assert data["valid_session_count"] == 0
    assert data["today_duration_sec"] >= 30
    assert data["week_duration_sec"] >= 30
    assert data["streak"] == 0  # <60s 不签到


def test_stats_is_user_scoped(client, token, app, other_user):
    """跨用户隔离：他人会话不进统计。"""
    from app.common.auth import create_token

    with app.app_context():
        other_token = create_token(2)
    sid = _create(client, other_token).get_json()["data"]["session"]["id"]
    _backdate_start_at(app, sid, 120)
    _complete(client, other_token, sid)

    assert _stats(client, other_token).get_json()["data"]["session_count"] >= 1  # 他人数据确实写进库

    data = _stats(client, token).get_json()["data"]
    assert data["session_count"] == 0
    assert data["today_duration_sec"] == 0


def test_stats_streak_today(client, token, app):
    """今天有签到 → 返回其 streak/total_days。"""
    tz = ZoneInfo(TZ_NAME)
    today = _utcnow().astimezone(tz).date()
    with app.app_context():
        db.session.add(TimerCheckin(user_id=1, checkin_date=today, streak=5, total_days=7))
        db.session.commit()

    data = _stats(client, token).get_json()["data"]
    assert data["streak"] == 5
    assert data["total_checkin_days"] == 7


def test_stats_streak_stale(client, token, app):
    """最近签到是前天 → streak 归零，total_days 不回退。"""
    tz = ZoneInfo(TZ_NAME)
    stale = _utcnow().astimezone(tz).date() - timedelta(days=2)
    with app.app_context():
        db.session.add(TimerCheckin(user_id=1, checkin_date=stale, streak=5, total_days=7))
        db.session.commit()

    data = _stats(client, token).get_json()["data"]
    assert data["streak"] == 0
    assert data["total_checkin_days"] == 7
