"""timer 健壮性测试：负时长钳制、他人会话 404。"""

from datetime import timedelta

from app.extensions import db
from app.modules.timer.models import TimerSession, _utcnow

TZ_NAME = "Asia/Shanghai"


def _headers(token):
    return {
        "X-Client-Timezone": TZ_NAME,
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
    }


def _create(client, token):
    return client.post("/api/v1/timer/sessions", json={"mode": "focus"}, headers=_headers(token))


def _set_start_at_future(app, session_id, seconds):
    with app.app_context():
        s = db.session.get(TimerSession, session_id)
        s.start_at = _utcnow() + timedelta(seconds=seconds)
        db.session.commit()


def _complete(client, token, session_id):
    return client.post(f"/api/v1/timer/sessions/{session_id}/complete", json={}, headers=_headers(token))


def _abort(client, token, session_id):
    return client.post(f"/api/v1/timer/sessions/{session_id}/abort", json={}, headers=_headers(token))


def test_negative_duration_is_clamped(client, token, app):
    """start_at 在未来 → 结算时长钳到 0，不签到，统计不被污染。"""
    sid = _create(client, token).get_json()["data"]["session"]["id"]
    _set_start_at_future(app, sid, 100)
    resp = _complete(client, token, sid)
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["session"]["duration_sec"] == 0
    assert data["checkin"] is None

    stats = client.get("/api/v1/timer/stats", headers=_headers(token)).get_json()["data"]
    assert stats["today_duration_sec"] == 0


def test_other_user_session_returns_not_found(client, token, app):
    """他人会话 complete/abort → 404，错误码 NOT_FOUND。"""
    from app.common.auth import create_token

    sid = _create(client, token).get_json()["data"]["session"]["id"]
    with app.app_context():
        other_token = create_token(999)

    for req in (_complete, _abort):
        r = req(client, other_token, sid)
        assert r.status_code == 404
        assert r.get_json()["error"]["code"] == "NOT_FOUND"
