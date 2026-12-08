"""TMR-07 签到自测：完成结算触发签到，覆盖首签/同日去重/幂等/连签/断签/时长门槛/abort 不签。"""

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


def _create(client, token):
    return client.post("/api/v1/timer/sessions", json={"mode": "focus"}, headers=_headers(token))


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


def _checkins(app):
    with app.app_context():
        return TimerCheckin.query.filter_by(user_id=1).order_by(TimerCheckin.checkin_date).all()


def _add_checkin(app, checkin_date, streak, total_days):
    with app.app_context():
        db.session.add(TimerCheckin(user_id=1, checkin_date=checkin_date, streak=streak, total_days=total_days))
        db.session.commit()


def _today():
    return _utcnow().astimezone(ZoneInfo(TZ_NAME)).date()


def test_first_checkin(client, token, app):
    """首次签到：1 条记录，streak=1、total_days=1、checkin_date=今天。"""
    sid = _create(client, token).get_json()["data"]["session"]["id"]
    _backdate_start_at(app, sid, 120)
    resp = _complete(client, token, sid)

    assert resp.status_code == 200
    assert resp.get_json()["data"]["session"]["status"] == "completed"

    rows = _checkins(app)
    assert len(rows) == 1
    assert rows[0].streak == 1
    assert rows[0].total_days == 1
    assert rows[0].checkin_date == _today()


def test_same_day_second_session_no_duplicate(client, token, app):
    """同一天第二次完成：不重复插入，streak/total_days 均不刷新。"""
    sid1 = _create(client, token).get_json()["data"]["session"]["id"]
    _backdate_start_at(app, sid1, 120)
    _complete(client, token, sid1)

    sid2 = _create(client, token).get_json()["data"]["session"]["id"]
    _backdate_start_at(app, sid2, 120)
    _complete(client, token, sid2)

    rows = _checkins(app)
    assert len(rows) == 1
    assert rows[0].streak == 1
    assert rows[0].total_days == 1


def test_repeat_complete_is_idempotent(client, token, app):
    """同一会话连续 complete 两次：幂等早返回，仍 1 条签到。"""
    sid = _create(client, token).get_json()["data"]["session"]["id"]
    _backdate_start_at(app, sid, 120)

    resp1 = _complete(client, token, sid)
    resp2 = _complete(client, token, sid)

    assert resp1.status_code == 200
    assert resp2.status_code == 200

    rows = _checkins(app)
    assert len(rows) == 1
    assert rows[0].streak == 1
    assert rows[0].total_days == 1


def test_streak_increment(client, token, app):
    """昨天有签到 streak=3 → 今天 streak=4；total_days=现有记录数+1=2。"""
    _add_checkin(app, _today() - timedelta(days=1), streak=3, total_days=1)

    sid = _create(client, token).get_json()["data"]["session"]["id"]
    _backdate_start_at(app, sid, 120)
    _complete(client, token, sid)

    rows = _checkins(app)
    assert len(rows) == 2
    today_row = [r for r in rows if r.checkin_date == _today()][0]
    assert today_row.streak == 4
    assert today_row.total_days == 2


def test_streak_reset_when_gap(client, token, app):
    """最近签到在前天 → 断签重置 streak=1；total_days 取 count+1=2 而非累加旧值 6。"""
    _add_checkin(app, _today() - timedelta(days=2), streak=3, total_days=5)

    sid = _create(client, token).get_json()["data"]["session"]["id"]
    _backdate_start_at(app, sid, 120)
    _complete(client, token, sid)

    rows = _checkins(app)
    assert len(rows) == 2
    today_row = [r for r in rows if r.checkin_date == _today()][0]
    assert today_row.streak == 1
    assert today_row.total_days == 2


def test_short_session_no_checkin(client, token, app):
    """时长不足 60s：不签到。"""
    sid = _create(client, token).get_json()["data"]["session"]["id"]
    _backdate_start_at(app, sid, 30)
    _complete(client, token, sid)

    rows = _checkins(app)
    assert len(rows) == 0


def test_abort_no_checkin(client, token, app):
    """abort 不触发签到。"""
    sid = _create(client, token).get_json()["data"]["session"]["id"]
    _backdate_start_at(app, sid, 120)
    _abort(client, token, sid)

    rows = _checkins(app)
    assert len(rows) == 0
