"""TMR-02 focus 模式 4 小时封顶自测：截断、边界（> 而非 >=）、pomodoro 不受限、abort 语义。"""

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


def _create(client, token, mode, planned_sec=None):
    payload = {"mode": mode}
    if planned_sec is not None:
        payload["planned_sec"] = planned_sec
    return client.post("/api/v1/timer/sessions", json=payload, headers=_headers(token))


def _backdate_start_at(app, session_id, seconds_ago):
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


def _abort(client, token, session_id):
    return client.post(
        f"/api/v1/timer/sessions/{session_id}/abort",
        json={},
        headers=_headers(token),
    )


def test_focus_complete_truncated_at_4h(client, token, app):
    """focus 5h → 截断 14400、cutoff=True、interrupted=False。"""
    sid = _create(client, token, "focus").get_json()["data"]["session"]["id"]
    _backdate_start_at(app, sid, 5 * 3600)
    resp = _complete(client, token, sid)
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["session"]["duration_sec"] == 14400
    assert data["session"]["cutoff_by_max_duration"] is True
    assert data["session"]["interrupted"] is False


def test_focus_complete_under_cap(client, token, app):
    """focus 2h → 不截断，duration ≈ 7200，cutoff=False。"""
    sid = _create(client, token, "focus").get_json()["data"]["session"]["id"]
    _backdate_start_at(app, sid, 2 * 3600)
    resp = _complete(client, token, sid)
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert 7195 <= data["session"]["duration_sec"] <= 7205
    assert data["session"]["cutoff_by_max_duration"] is False
    assert data["session"]["interrupted"] is False


def test_pomodoro_complete_no_cap(client, token, app):
    """pomodoro 6h → 不触发 4h 封顶，duration ≈ 21600。"""
    sid = _create(client, token, "pomodoro", 1500).get_json()["data"]["session"]["id"]
    _backdate_start_at(app, sid, 6 * 3600)
    resp = _complete(client, token, sid)
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert 21595 <= data["session"]["duration_sec"] <= 21605
    assert data["session"]["cutoff_by_max_duration"] is False
    assert data["session"]["interrupted"] is False


def test_focus_complete_at_exact_cap(client, token, app):
    """focus 恰好 14400s → 不截断（验证条件是 > 而非 >=）。"""
    sid = _create(client, token, "focus").get_json()["data"]["session"]["id"]
    _backdate_start_at(app, sid, 14400)
    resp = _complete(client, token, sid)
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["session"]["duration_sec"] == 14400
    assert data["session"]["cutoff_by_max_duration"] is False
    assert data["session"]["interrupted"] is False


def test_focus_abort_no_cap(client, token, app):
    """abort 未超时 focus → aborted、cutoff=False、interrupted=False。"""
    sid = _create(client, token, "focus").get_json()["data"]["session"]["id"]
    _backdate_start_at(app, sid, 2 * 3600)
    resp = _abort(client, token, sid)
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["session"]["status"] == "aborted"
    assert data["session"]["cutoff_by_max_duration"] is False
    assert data["session"]["interrupted"] is False


def test_focus_abort_truncated(client, token, app):
    """abort 超时 focus 5h → aborted、duration=14400、cutoff=True、interrupted=False。"""
    sid = _create(client, token, "focus").get_json()["data"]["session"]["id"]
    _backdate_start_at(app, sid, 5 * 3600)
    resp = _abort(client, token, sid)
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["session"]["status"] == "aborted"
    assert data["session"]["duration_sec"] == 14400
    assert data["session"]["cutoff_by_max_duration"] is True
    assert data["session"]["interrupted"] is False
