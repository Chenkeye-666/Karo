"""TMR-03 countdown 到点懒结算测试。"""

from datetime import timedelta

from app.extensions import db
from app.modules.timer.models import TimerSession, TimerCheckin, TimerStatus, _utcnow

TZ_NAME = "Asia/Shanghai"


def _headers(token):
    return {
        "X-Client-Timezone": TZ_NAME,
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
    }


def _create_countdown(client, token):
    target = _utcnow() + timedelta(hours=1)
    resp = client.post("/api/v1/timer/sessions", json={"mode": "countdown", "target_end_at": target.isoformat()}, headers=_headers(token))
    return resp.get_json()["data"]["session"]["id"]


def _create_focus(client, token):
    return client.post("/api/v1/timer/sessions", json={"mode": "focus"}, headers=_headers(token))


def _expire(app, sid, total_sec=3600, seconds_ago=60):
    with app.app_context():
        s = db.session.get(TimerSession, sid)
        s.start_at = _utcnow() - timedelta(seconds=total_sec)
        s.target_end_at = _utcnow() - timedelta(seconds=seconds_ago)
        db.session.commit()


def _active(client, token):
    return client.get("/api/v1/timer/sessions/active", headers=_headers(token))


def test_countdown_auto_settles_on_active(client, token, app):
    """countdown 已过点 → GET active 无会话，库中 completed、end_at==target_end_at、duration==3540，已签到。"""
    sid = _create_countdown(client, token)
    _expire(app, sid)

    resp = _active(client, token)
    assert resp.get_json()["data"]["session"] is None

    with app.app_context():
        s = db.session.get(TimerSession, sid)
        assert s.status == TimerStatus.COMPLETED
        assert s.end_at == s.target_end_at
        assert s.duration_sec == 3540
        assert TimerCheckin.query.filter_by(user_id=1).count() == 1


def test_countdown_expired_complete_is_idempotent(client, token, app):
    """已过点 countdown 再 complete → complete 自己结算并签到（checkin 非 None），duration 仍 3540。"""
    sid = _create_countdown(client, token)
    _expire(app, sid)

    resp = client.post(f"/api/v1/timer/sessions/{sid}/complete", json={}, headers=_headers(token))
    assert resp.status_code == 200
    assert resp.get_json()["data"]["checkin"] is not None

    with app.app_context():
        s = db.session.get(TimerSession, sid)
        assert s.duration_sec == 3540


def test_paused_countdown_not_settled(client, token, app):
    """paused countdown 已过点 → 不结算，active 仍返回且 paused。"""
    sid = _create_countdown(client, token)
    client.patch(f"/api/v1/timer/sessions/{sid}", json={"action": "pause"}, headers=_headers(token))
    _expire(app, sid)

    resp = _active(client, token)
    session = resp.get_json()["data"]["session"]
    assert session is not None
    assert session["status"] == "paused"


def test_resume_after_target_settles_immediately(client, token, app):
    """paused countdown 已过点后 resume → 立刻结算为 completed。"""
    sid = _create_countdown(client, token)
    client.patch(f"/api/v1/timer/sessions/{sid}", json={"action": "pause"}, headers=_headers(token))
    _expire(app, sid)

    resp = client.patch(f"/api/v1/timer/sessions/{sid}", json={"action": "resume"}, headers=_headers(token))
    assert resp.status_code == 200

    with app.app_context():
        s = db.session.get(TimerSession, sid)
        assert s.status == TimerStatus.COMPLETED


def test_create_after_expired_countdown_not_blocked(client, token, app):
    """过点 countdown 已收敛后，新建会话不被 409。"""
    sid = _create_countdown(client, token)
    _expire(app, sid)

    resp = _create_focus(client, token)
    assert resp.status_code == 201


def test_resume_after_target_does_not_deduct_post_target_pause(client, token, app):
    """resume 时 target 之后的暂停不计入，避免时长少算。"""
    sid = _create_countdown(client, token)
    client.patch(f"/api/v1/timer/sessions/{sid}", json={"action": "pause"}, headers=_headers(token))
    with app.app_context():
        s = db.session.get(TimerSession, sid)
        s.start_at = _utcnow() - timedelta(seconds=3600)
        s.target_end_at = _utcnow() - timedelta(seconds=60)
        s.paused_at = _utcnow() - timedelta(seconds=6)
        db.session.commit()

    resp = client.patch(f"/api/v1/timer/sessions/{sid}", json={"action": "resume"}, headers=_headers(token))
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["session"]["status"] == "completed"
    assert data["session"]["duration_sec"] == 3540

    with app.app_context():
        s = db.session.get(TimerSession, sid)
        assert s.duration_sec == 3540
        assert s.status == TimerStatus.COMPLETED
