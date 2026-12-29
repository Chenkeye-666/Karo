"""timer 返修新增用例（B 审查 5 项回归）：状态迁移原子性、并发建会话、账号锁定、签到统计口径、幂等 complete。"""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.extensions import db
from app.modules.account.models import UserAccount
from app.modules.timer import repository as repo
from app.modules.timer.models import TimerCheckin, TimerSession, TimerStatus, _utcnow
from app.modules.timer.schemas import UTCDateTimeField

TZ_NAME = "Asia/Shanghai"
TZ_EAST = "Pacific/Kiritimati"   # UTC+14
TZ_WEST = "Pacific/Honolulu"     # UTC-10


def _headers(token):
    return {
        "X-Client-Timezone": TZ_NAME,
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
    }


def _headers_tz(token, tz_name):
    return {
        "X-Client-Timezone": tz_name,
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
    }


def _create(client, token, payload=None):
    return client.post("/api/v1/timer/sessions", json=payload or {"mode": "focus"}, headers=_headers(token))


def _patch(client, token, session_id, action):
    return client.patch(f"/api/v1/timer/sessions/{session_id}", json={"action": action}, headers=_headers(token))


def _complete(client, token, session_id):
    return client.post(f"/api/v1/timer/sessions/{session_id}/complete", json={}, headers=_headers(token))


def _abort(client, token, session_id):
    return client.post(f"/api/v1/timer/sessions/{session_id}/abort", json={}, headers=_headers(token))


def _stats(client, token):
    return client.get("/api/v1/timer/stats", headers=_headers(token))


def _backdate_start_at(app, session_id, seconds_ago):
    """把 start_at 回拨到过去 seconds_ago 秒（注意是减，别照抄 future 版 + seconds）。"""
    with app.app_context():
        s = db.session.get(TimerSession, session_id)
        s.start_at = _utcnow() - timedelta(seconds=seconds_ago)
        db.session.commit()


def test_transition_after_complete_rejected(client, token, app):
    """complete 后 pause/resume/heartbeat 全部 409。"""
    sid = _create(client, token).get_json()["data"]["session"]["id"]
    _backdate_start_at(app, sid, 120)
    assert _complete(client, token, sid).status_code == 200
    for action in ("pause", "resume", "heartbeat"):
        resp = _patch(client, token, sid, action)
        assert resp.status_code == 409
        assert resp.get_json()["error"]["code"] == "SESSION_STATE_INVALID"


def test_transition_rowcount_zero(client, token, app):
    """对 completed 会话直接调 repo.transition_session 返回 0。"""
    sid = _create(client, token).get_json()["data"]["session"]["id"]
    _backdate_start_at(app, sid, 120)
    _complete(client, token, sid)
    with app.app_context():
        now = _utcnow()
        rc = repo.transition_session(1, sid, (TimerStatus.ONGOING,),
                                     {"status": TimerStatus.PAUSED, "paused_at": now, "updated_at": now})
        assert rc == 0


def test_create_second_active_conflict(client, token):
    """已有 ongoing 时再建返回 409 SESSION_ACTIVE，失败后仍能 abort 那条活跃会话。"""
    sid = _create(client, token).get_json()["data"]["session"]["id"]
    resp = _create(client, token)
    assert resp.status_code == 409
    assert resp.get_json()["error"]["code"] == "SESSION_ACTIVE"
    assert _abort(client, token, sid).status_code == 200


def test_locked_user_rejected(client, token, app):
    """user 1 被锁后 create/complete/stats 三入口均 401。"""
    with app.app_context():
        u = db.session.get(UserAccount, 1)
        u.status = "locked"
        db.session.commit()
    assert _create(client, token).status_code == 401
    assert _complete(client, token, 1).status_code == 401
    assert _stats(client, token).status_code == 401


def test_stats_streak_keeps_yesterday(client, token, app):
    """昨天签到、今天未签 → streak 等于昨天的 streak。"""
    tz = ZoneInfo(TZ_NAME)
    yesterday = _utcnow().astimezone(tz).date() - timedelta(days=1)
    with app.app_context():
        db.session.add(TimerCheckin(user_id=1, checkin_date=yesterday, streak=4, total_days=4))
        db.session.commit()
    data = _stats(client, token).get_json()["data"]
    assert data["streak"] == 4
    assert data["total_checkin_days"] == 1


def test_stats_total_days_is_count(client, token, app):
    """3 条带断档的签到 → total_checkin_days == 3（统计条数）。"""
    tz = ZoneInfo(TZ_NAME)
    base = _utcnow().astimezone(tz).date()
    with app.app_context():
        for i, days_ago in enumerate((10, 5, 1), start=1):
            db.session.add(TimerCheckin(user_id=1, checkin_date=base - timedelta(days=days_ago), streak=i, total_days=99))
        db.session.commit()
    data = _stats(client, token).get_json()["data"]
    assert data["total_checkin_days"] == 3


def test_stats_streak_zero_after_gap(client, token, app):
    """最近签到在前天 → streak == 0。"""
    tz = ZoneInfo(TZ_NAME)
    stale = _utcnow().astimezone(tz).date() - timedelta(days=2)
    with app.app_context():
        db.session.add(TimerCheckin(user_id=1, checkin_date=stale, streak=5, total_days=7))
        db.session.commit()
    data = _stats(client, token).get_json()["data"]
    assert data["streak"] == 0
    assert data["total_checkin_days"] == 1


def test_complete_expired_countdown_returns_checkin(client, token, app):
    """已过点 countdown ongoing → complete 返回 checkin，end_at == target_end_at，duration 不含过期后时间。"""
    target = _utcnow() + timedelta(seconds=30)
    created = _create(client, token, {"mode": "countdown", "target_end_at": target.isoformat()})
    sid = created.get_json()["data"]["session"]["id"]
    with app.app_context():
        s = db.session.get(TimerSession, sid)
        now = _utcnow()
        s.start_at = now - timedelta(seconds=300)
        s.target_end_at = now - timedelta(seconds=60)
        db.session.commit()

    resp = _complete(client, token, sid)
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["checkin"] is not None
    with app.app_context():
        s = db.session.get(TimerSession, sid)
        assert s.end_at == s.target_end_at
        assert s.duration_sec == 240


def test_month_out_of_range_422(client, token):
    """month 年份越界 → 422。"""
    for month in ("9999-12", "0001-01"):
        resp = client.get("/api/v1/timer/stats/month", query_string={"month": month}, headers=_headers(token))
        assert resp.status_code == 422


def test_month_blank_subject_tag_ignored(client, token):
    """subject_tag 空串与不传结果一致。"""
    a = client.get("/api/v1/timer/stats/month", query_string={"subject_tag": ""}, headers=_headers(token)).get_json()["data"]
    b = client.get("/api/v1/timer/stats/month", headers=_headers(token)).get_json()["data"]
    assert a == b


def test_utc_datetime_field_serializes_z():
    """+08:00 的 aware datetime → dump 输出转 UTC 且以 Z 结尾。"""
    value = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone(timedelta(hours=8)))
    out = UTCDateTimeField()._serialize(value, None, None)
    assert out == "2026-01-01T04:00:00Z"


def test_complete_idempotent_no_dup_checkin(client, token, app):
    """complete 幂等：第二次不重复签到、duration_sec 不变。"""
    sid = _create(client, token).get_json()["data"]["session"]["id"]
    _backdate_start_at(app, sid, 120)

    first = _complete(client, token, sid)
    assert first.status_code == 200
    data1 = first.get_json()["data"]
    assert data1["checkin"] is not None
    d = data1["session"]["duration_sec"]
    assert d > 0

    second = _complete(client, token, sid)
    assert second.status_code == 200
    data2 = second.get_json()["data"]
    assert data2["checkin"] is None
    assert data2["session"]["status"] == "completed"
    assert data2["session"]["duration_sec"] == d

    with app.app_context():
        assert db.session.query(TimerCheckin).filter_by(user_id=1).count() == 1


def test_checkin_refuses_backdated_date(client, token, app):
    """客户端切时区导致本地日期倒退时，拒绝给更早日期补签。"""
    future = _utcnow().astimezone(ZoneInfo(TZ_EAST)).date() + timedelta(days=1)
    with app.app_context():
        db.session.add(TimerCheckin(user_id=1, checkin_date=future, streak=1, total_days=1))
        db.session.commit()

    created = client.post("/api/v1/timer/sessions", json={"mode": "focus"}, headers=_headers_tz(token, TZ_WEST))
    sid = created.get_json()["data"]["session"]["id"]
    _backdate_start_at(app, sid, 120)
    done = client.post(f"/api/v1/timer/sessions/{sid}/complete", json={}, headers=_headers_tz(token, TZ_WEST))
    assert done.status_code == 200
    assert done.get_json()["data"]["checkin"] is None
    with app.app_context():
        assert db.session.query(TimerCheckin).filter_by(user_id=1).count() == 1


def test_abort_expired_countdown_returns_409(client, token, app):
    """已到点 ongoing countdown 调 abort → 先 settle 成 completed，再 409。"""
    target = _utcnow() + timedelta(seconds=30)
    created = _create(client, token, {"mode": "countdown", "target_end_at": target.isoformat()})
    sid = created.get_json()["data"]["session"]["id"]
    with app.app_context():
        s = db.session.get(TimerSession, sid)
        now = _utcnow()
        s.start_at = now - timedelta(seconds=300)
        s.target_end_at = now - timedelta(seconds=60)
        db.session.commit()

    resp = _abort(client, token, sid)
    assert resp.status_code == 409
    assert resp.get_json()["error"]["code"] == "SESSION_STATE_INVALID"
    with app.app_context():
        s = db.session.get(TimerSession, sid)
        assert s.status == TimerStatus.COMPLETED
        assert s.end_at == s.target_end_at


def test_abort_paused_countdown_truncates(client, token, app):
    """paused 过期 countdown 调 abort → 正常 aborted，时长按 target_end_at 截断，不签到。"""
    target = _utcnow() + timedelta(seconds=30)
    created = _create(client, token, {"mode": "countdown", "target_end_at": target.isoformat()})
    sid = created.get_json()["data"]["session"]["id"]
    _patch(client, token, sid, "pause")
    with app.app_context():
        s = db.session.get(TimerSession, sid)
        now = _utcnow()
        s.start_at = now - timedelta(seconds=600)
        s.paused_at = now - timedelta(seconds=120)
        s.target_end_at = now - timedelta(seconds=60)
        db.session.commit()

    resp = _abort(client, token, sid)
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["session"]["status"] == "aborted"
    assert data["session"]["duration_sec"] == 480
    with app.app_context():
        assert db.session.query(TimerCheckin).filter_by(user_id=1).count() == 0


def test_timer_export_user_data(client, token, app):
    from app.modules.timer import service as timer_service
    with app.app_context():
        s = TimerSession(user_id=1, start_at=_utcnow() - timedelta(minutes=30), status=TimerStatus.COMPLETED, end_at=_utcnow())
        c = TimerCheckin(user_id=1, checkin_date=datetime.now(timezone.utc).date())
        db.session.add_all([s, c])
        db.session.commit()
        sid = s.id

        data = timer_service.export_user_data(1)
        assert set(data.keys()) == {"sessions", "checkins", "truncated"}
        assert data["truncated"] is False
        assert [x["id"] for x in data["sessions"]] == [sid]
        assert "elapsed_sec" not in data["sessions"][0]
        assert len(data["checkins"]) == 1
        assert set(data["checkins"][0].keys()) == {"id", "checkin_date", "streak", "total_days", "created_at", "updated_at"}

        data2 = timer_service.export_user_data(2)
        assert data2["sessions"] == [] and data2["checkins"] == []
