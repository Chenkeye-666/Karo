"""TMR-01 heartbeat 状态守卫：ongoing 200、completed/aborted 409（与 pause/resume 一致）。"""

from conftest import auth


def _create(client, token):
    return client.post("/api/v1/timer/sessions", json={"mode": "focus"}, headers=auth(token))


def _heartbeat(client, token, session_id):
    return client.patch(f"/api/v1/timer/sessions/{session_id}", json={"action": "heartbeat"}, headers=auth(token))


def _complete(client, token, session_id):
    return client.post(f"/api/v1/timer/sessions/{session_id}/complete", json={}, headers=auth(token))


def _abort(client, token, session_id):
    return client.post(f"/api/v1/timer/sessions/{session_id}/abort", json={}, headers=auth(token))


def test_heartbeat_ongoing_200(client, token):
    sid = _create(client, token).get_json()["data"]["session"]["id"]
    resp = _heartbeat(client, token, sid)
    assert resp.status_code == 200
    assert resp.get_json()["data"]["session"]["status"] == "ongoing"


def test_heartbeat_completed_409(client, token):
    sid = _create(client, token).get_json()["data"]["session"]["id"]
    _complete(client, token, sid)
    resp = _heartbeat(client, token, sid)
    assert resp.status_code == 409
    assert resp.get_json()["error"]["code"] == "SESSION_STATE_INVALID"


def test_heartbeat_aborted_409(client, token):
    sid = _create(client, token).get_json()["data"]["session"]["id"]
    _abort(client, token, sid)
    resp = _heartbeat(client, token, sid)
    assert resp.status_code == 409
    assert resp.get_json()["error"]["code"] == "SESSION_STATE_INVALID"
