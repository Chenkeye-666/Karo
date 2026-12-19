"""TMR-08 GET /timer/sessions/active 自测：进行中/暂停会话的重启恢复。"""


def _headers(token):
    return {
        "X-Client-Timezone": "Asia/Shanghai",
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
    }


def _create(client, token, payload):
    return client.post("/api/v1/timer/sessions", json=payload, headers=_headers(token))


def _active(client, token):
    return client.get("/api/v1/timer/sessions/active", headers=_headers(token))


def test_active_empty_returns_null(client, token):
    """无进行中/暂停会话 → session=null。"""
    resp = _active(client, token)
    assert resp.status_code == 200
    assert resp.get_json()["data"]["session"] is None


def test_active_returns_ongoing_session(client, token):
    """存在 ongoing 会话 → 返回该会话（历史别名「高数」归一为「数学」）。"""
    _create(client, token, {"mode": "focus", "subject_tag": "高数"})
    resp = _active(client, token)
    assert resp.status_code == 200
    session = resp.get_json()["data"]["session"]
    assert session is not None
    assert session["status"] == "ongoing"
    assert session["subject_tag"] == "数学"


def test_active_returns_paused_session(client, token):
    """存在 paused 会话 → 也返回（active 口径含 paused）。"""
    created = _create(client, token, {"mode": "focus"})
    session_id = created.get_json()["data"]["session"]["id"]
    client.patch(
        f"/api/v1/timer/sessions/{session_id}",
        json={"action": "pause"},
        headers=_headers(token),
    )
    resp = _active(client, token)
    assert resp.status_code == 200
    session = resp.get_json()["data"]["session"]
    assert session is not None
    assert session["status"] == "paused"


def test_active_excludes_completed(client, token):
    """completed 会话不算活跃，返回 null。"""
    created = _create(client, token, {"mode": "focus"})
    session_id = created.get_json()["data"]["session"]["id"]
    client.post(
        f"/api/v1/timer/sessions/{session_id}/complete",
        json={},
        headers=_headers(token),
    )
    resp = _active(client, token)
    assert resp.status_code == 200
    assert resp.get_json()["data"]["session"] is None


def test_active_is_user_scoped(client, token, app, other_user):
    """只返回当前用户的会话，不越权返回他人会话。"""
    from app.common.auth import create_token

    with app.app_context():
        other_token = create_token(2)
    created = _create(client, other_token, {"mode": "focus"})
    assert created.status_code == 201
    assert _active(client, other_token).get_json()["data"]["session"] is not None

    resp = _active(client, token)
    assert resp.status_code == 200
    assert resp.get_json()["data"]["session"] is None
