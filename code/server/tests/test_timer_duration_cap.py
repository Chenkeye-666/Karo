"""TMR-02 focus 模式 4 小时结算上限自测：截断、暂停抵扣、countdown 不受影响、abort 截断。"""

from datetime import timedelta

from app.extensions import db
from app.modules.timer.models import TimerSession, TimerMode, TimerStatus, _utcnow


def _headers(token):
    return {
        "X-Client-Timezone": "Asia/Shanghai",
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
    }


def _add_session(app, mode, start_offset_sec, paused_sec=0, interrupt_count=0):
    """直接落库一条 ongoing 会话，返回 session_id。"""
    with app.app_context():
        s = TimerSession(
            user_id=1,
            mode=TimerMode(mode),
            subject_tag="未分类",
            status=TimerStatus.ONGOING,
            start_at=_utcnow() - timedelta(seconds=start_offset_sec),
            target_end_at=None,
            paused_at=None,
            paused_sec=paused_sec,
            duration_sec=None,
            interrupted=False,
            interrupt_count=interrupt_count,
        )
        db.session.add(s)
        db.session.commit()
        return s.id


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
    """focus 5h → 截断为 14400 且 interrupted=True。"""
    sid = _add_session(app, "focus", 5 * 3600)
    resp = _complete(client, token, sid)
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["duration_sec"] == 14400
    assert data["interrupted"] is True
    assert data["status"] == "completed"


def test_focus_complete_under_cap_untouched(client, token, app):
    """focus 2h → 不截断，duration ≈ 7200，interrupted=False。"""
    sid = _add_session(app, "focus", 2 * 3600)
    resp = _complete(client, token, sid)
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert 7195 <= data["duration_sec"] <= 7210
    assert data["interrupted"] is False


def test_focus_pause_deducted_before_cap(client, token, app):
    """focus 6h、暂停 2.5h → 净 3.5h 不截断（证明按净时长而非总时长）。"""
    sid = _add_session(app, "focus", 6 * 3600, paused_sec=9000)
    resp = _complete(client, token, sid)
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert 12595 <= data["duration_sec"] <= 12610
    assert data["interrupted"] is False


def test_focus_pause_not_enough_still_truncated(client, token, app):
    """focus 6h、暂停 0.5h → 净 5.5h 仍截断为 14400。"""
    sid = _add_session(app, "focus", 6 * 3600, paused_sec=1800)
    resp = _complete(client, token, sid)
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["duration_sec"] == 14400
    assert data["interrupted"] is True


def test_countdown_long_session_not_truncated(client, token, app):
    """countdown 8h → 不被 4h 兜底误伤，duration ≈ 28800。"""
    sid = _add_session(app, "countdown", 8 * 3600)
    resp = _complete(client, token, sid)
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert 28795 <= data["duration_sec"] <= 28810
    assert data["interrupted"] is False


def test_focus_abort_truncated_and_count_untouched(client, token, app):
    """focus 5h abort → 截断为 14400、interrupted=True、interrupt_count 保持不变。"""
    sid = _add_session(app, "focus", 5 * 3600, interrupt_count=3)
    resp = _abort(client, token, sid)
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["status"] == "aborted"
    assert data["duration_sec"] == 14400
    assert data["interrupted"] is True
    assert data["interrupt_count"] == 3
