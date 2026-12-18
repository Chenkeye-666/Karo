"""timer 响应形状契约测试：单资源 {session}、complete 补 checkin、active 无会话 {session:null}、elapsed_sec。"""

from datetime import timedelta
from zoneinfo import ZoneInfo

from app.extensions import db
from app.modules.timer.models import TimerSession, _utcnow
from app.modules.timer import service as timer_service

TZ_NAME = "Asia/Shanghai"


def _headers(token):
    return {
        "X-Client-Timezone": TZ_NAME,
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
    }


def _create(client, token, mode="focus", **extra):
    return client.post("/api/v1/timer/sessions", json={"mode": mode, **extra}, headers=_headers(token))


def _backdate_start_at(app, session_id, seconds_ago):
    with app.app_context():
        s = db.session.get(TimerSession, session_id)
        s.start_at = _utcnow() - timedelta(seconds=seconds_ago)
        db.session.commit()


def _patch(client, token, session_id, action):
    return client.patch(f"/api/v1/timer/sessions/{session_id}", json={"action": action}, headers=_headers(token))


def _complete(client, token, session_id):
    return client.post(f"/api/v1/timer/sessions/{session_id}/complete", json={}, headers=_headers(token))


def _abort(client, token, session_id):
    return client.post(f"/api/v1/timer/sessions/{session_id}/abort", json={}, headers=_headers(token))


def _active(client, token):
    return client.get("/api/v1/timer/sessions/active", headers=_headers(token))


def test_create_returns_session_wrapper(client, token):
    """POST /sessions 返回 201，data 顶层只有 {session}，session.id 存在。"""
    resp = _create(client, token, "focus")
    assert resp.status_code == 201
    data = resp.get_json()["data"]
    assert set(data.keys()) == {"session"}
    assert "id" in data["session"]


def test_patch_returns_session_wrapper(client, token):
    """PATCH 返回 {session}，status 为 paused。"""
    sid = _create(client, token, "focus").get_json()["data"]["session"]["id"]
    resp = _patch(client, token, sid, "pause")
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert set(data.keys()) == {"session"}
    assert data["session"]["status"] == "paused"


def test_complete_returns_session_and_checkin(client, token, app):
    """complete 返回 {session,checkin}，≥60s 会话 checkin 非空且日期是 YYYY-MM-DD 字符串。"""
    sid = _create(client, token, "focus").get_json()["data"]["session"]["id"]
    _backdate_start_at(app, sid, 120)
    resp = _complete(client, token, sid)
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert set(data.keys()) == {"session", "checkin"}
    checkin = data["checkin"]
    assert checkin is not None
    assert checkin["streak"] == 1
    assert checkin["total_days"] == 1
    assert isinstance(checkin["checkin_date"], str)
    assert checkin["checkin_date"] == _utcnow().astimezone(ZoneInfo(TZ_NAME)).date().isoformat()


def test_complete_idempotent_checkin_null(client, token, app):
    """幂等再次 complete 返回 200 且 checkin 为 null。"""
    sid = _create(client, token, "focus").get_json()["data"]["session"]["id"]
    _backdate_start_at(app, sid, 120)
    _complete(client, token, sid)
    resp2 = _complete(client, token, sid)
    assert resp2.status_code == 200
    assert resp2.get_json()["data"]["checkin"] is None


def test_abort_returns_session_no_checkin(client, token):
    """abort 返回 {session} 且 status=aborted，顶层没有 checkin 键。"""
    sid = _create(client, token, "focus").get_json()["data"]["session"]["id"]
    resp = _abort(client, token, sid)
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert "session" in data
    assert "checkin" not in data
    assert data["session"]["status"] == "aborted"


def test_complete_empty_body_200(client, token):
    """complete 空 body（裸请求）仍 200。"""
    sid = _create(client, token, "focus").get_json()["data"]["session"]["id"]
    resp = client.post(f"/api/v1/timer/sessions/{sid}/complete", data="", headers=_headers(token))
    assert resp.status_code == 200


def test_abort_empty_body_200(client, token):
    """abort 空 body（裸请求）仍 200。"""
    sid = _create(client, token, "focus").get_json()["data"]["session"]["id"]
    resp = client.post(f"/api/v1/timer/sessions/{sid}/abort", data="", headers=_headers(token))
    assert resp.status_code == 200


def test_active_empty_returns_session_null(client, token):
    """GET active 无会话时返回 {session:null}，不是 data 为 null。"""
    resp = _active(client, token)
    assert resp.status_code == 200
    assert resp.get_json()["data"] == {"session": None}


def test_elapsed_sec_ongoing(client, token, app):
    """ongoing 会话把 start_at 改到 120 秒前，elapsed_sec 落在 118~122。"""
    sid = _create(client, token, "focus").get_json()["data"]["session"]["id"]
    _backdate_start_at(app, sid, 120)
    with app.app_context():
        s = db.session.get(TimerSession, sid)
        assert 118 <= timer_service.elapsed_sec(s) <= 122


def test_create_session_deadlock_returns_409(client, token, monkeypatch):
    """commit 抛 1213 死锁且加锁回读有活跃会话 → 409 SESSION_ACTIVE。"""
    from sqlalchemy.exc import OperationalError
    from app.modules.timer import repository

    calls = {"n": 0}

    def fake_lock(user_id):
        calls["n"] += 1
        return [object()] if calls["n"] > 1 else []

    def raise_deadlock():
        raise OperationalError("COMMIT", {}, Exception(1213, "Deadlock found"))

    monkeypatch.setattr(repository, "lock_active_sessions", fake_lock)
    monkeypatch.setattr(db.session, "commit", raise_deadlock)

    resp = client.post("/api/v1/timer/sessions", json={"mode": "focus"}, headers=_headers(token))
    assert resp.status_code == 409
    assert resp.get_json()["error"]["code"] == "SESSION_ACTIVE"


def test_create_session_deadlock_no_active_reraises(client, token, monkeypatch):
    """commit 抛 1213 死锁但加锁回读无活跃会话 → 原异常不被吞（500）。"""
    from sqlalchemy.exc import OperationalError
    from app.modules.timer import repository

    def raise_deadlock():
        raise OperationalError("COMMIT", {}, Exception(1213, "Deadlock found"))

    monkeypatch.setattr(repository, "lock_active_sessions", lambda user_id: [])
    monkeypatch.setattr(db.session, "commit", raise_deadlock)

    resp = client.post("/api/v1/timer/sessions", json={"mode": "focus"}, headers=_headers(token))
    assert resp.status_code == 500
