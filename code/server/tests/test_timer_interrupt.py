"""TMR-05 POST /timer/sessions/{id}/interrupt 中断上报自测。"""

from app.common.auth import create_token


def _headers(token):
    return {
        "X-Client-Timezone": "Asia/Shanghai",
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
    }


def _create(client, token, mode="focus"):
    return client.post("/api/v1/timer/sessions", json={"mode": mode}, headers=_headers(token))


def _interrupt(client, token, session_id, body=None):
    return client.post(
        f"/api/v1/timer/sessions/{session_id}/interrupt",
        json=body or {},
        headers=_headers(token),
    )


def _pause(client, token, session_id):
    return client.patch(
        f"/api/v1/timer/sessions/{session_id}",
        json={"action": "pause"},
        headers=_headers(token),
    )


def _complete(client, token, session_id):
    return client.post(
        f"/api/v1/timer/sessions/{session_id}/complete",
        json={},
        headers=_headers(token),
    )


def test_interrupt_ongoing_default(client, token):
    """ongoing 默认上报 → 200；interrupted=True、interrupt_count=1、status 不变、未结算。"""
    sid = _create(client, token).get_json()["data"]["session"]["id"]
    resp = _interrupt(client, token, sid)
    assert resp.status_code == 200
    data = resp.get_json()["data"]["session"]
    assert data["interrupted"] is True
    assert data["interrupt_count"] == 1
    assert data["status"] == "ongoing"
    assert data["end_at"] is None
    assert data["duration_sec"] is None


def test_interrupt_with_count(client, token):
    """带 count=3 → interrupt_count=3。"""
    sid = _create(client, token).get_json()["data"]["session"]["id"]
    resp = _interrupt(client, token, sid, {"count": 3})
    assert resp.status_code == 200
    assert resp.get_json()["data"]["session"]["interrupt_count"] == 3


def test_interrupt_paused(client, token):
    """paused 会话可上报 → 200，status 仍 paused。"""
    sid = _create(client, token).get_json()["data"]["session"]["id"]
    _pause(client, token, sid)
    resp = _interrupt(client, token, sid)
    assert resp.status_code == 200
    data = resp.get_json()["data"]["session"]
    assert data["interrupted"] is True
    assert data["status"] == "paused"


def test_interrupt_completed_conflict(client, token):
    """completed 会话上报 → 409 SESSION_STATE_INVALID。"""
    sid = _create(client, token).get_json()["data"]["session"]["id"]
    _complete(client, token, sid)
    resp = _interrupt(client, token, sid)
    assert resp.status_code == 409
    assert resp.get_json()["error"]["code"] == "SESSION_STATE_INVALID"


def test_interrupt_not_found(client, token):
    """不存在 id → 404 NOT_FOUND。"""
    resp = _interrupt(client, token, 999999)
    assert resp.status_code == 404
    assert resp.get_json()["error"]["code"] == "NOT_FOUND"


def test_interrupt_other_user_not_found(client, token, app, other_user):
    """越权：token(1) 上报他人(user 2)会话 → 404。"""
    with app.app_context():
        other_token = create_token(2)
    sid = _create(client, other_token).get_json()["data"]["session"]["id"]
    resp = _interrupt(client, token, sid)
    assert resp.status_code == 404
    assert resp.get_json()["error"]["code"] == "NOT_FOUND"


def test_interrupt_invalid_count(client, token):
    """count=0 与 count=100 → 422 VALIDATION_ERROR。"""
    sid = _create(client, token).get_json()["data"]["session"]["id"]
    resp0 = _interrupt(client, token, sid, {"count": 0})
    assert resp0.status_code == 422
    assert resp0.get_json()["error"]["code"] == "VALIDATION_ERROR"
    resp100 = _interrupt(client, token, sid, {"count": 100})
    assert resp100.status_code == 422
    assert resp100.get_json()["error"]["code"] == "VALIDATION_ERROR"


def test_complete_keeps_interrupted(client, token):
    """防覆盖：先上报 interrupt（interrupted=True），再 complete → interrupted 仍 True。"""
    sid = _create(client, token).get_json()["data"]["session"]["id"]
    _interrupt(client, token, sid)
    resp = _complete(client, token, sid)
    assert resp.status_code == 200
    assert resp.get_json()["data"]["session"]["interrupted"] is True


def test_interrupt_broken_json_422(client, token):
    """interrupt 非法 JSON（"{broken"）→ 422，不落库。"""
    sid = _create(client, token).get_json()["data"]["session"]["id"]
    resp = client.post(
        f"/api/v1/timer/sessions/{sid}/interrupt",
        data="{broken",
        headers=_headers(token),
    )
    assert resp.status_code == 422
    assert resp.get_json()["error"]["code"] == "VALIDATION_ERROR"


def test_interrupt_non_object_json_422(client, token):
    """interrupt 非对象 JSON（[]）→ 422，不落库。"""
    sid = _create(client, token).get_json()["data"]["session"]["id"]
    resp = client.post(
        f"/api/v1/timer/sessions/{sid}/interrupt",
        json=[],
        headers=_headers(token),
    )
    assert resp.status_code == 422
    assert resp.get_json()["error"]["code"] == "VALIDATION_ERROR"


def test_interrupt_empty_body_200(client, token):
    """interrupt 空 body（裸请求）仍 200，count 走默认 1。"""
    sid = _create(client, token).get_json()["data"]["session"]["id"]
    resp = client.post(
        f"/api/v1/timer/sessions/{sid}/interrupt",
        data="",
        headers=_headers(token),
    )
    assert resp.status_code == 200
    assert resp.get_json()["data"]["session"]["interrupted"] is True
