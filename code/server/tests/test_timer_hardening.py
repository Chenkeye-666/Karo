"""timer 加固测试：resume 空 paused_at 守卫、stats/month 科目筛选、生产 SECRET_KEY 守卫。"""

from datetime import timedelta

import pytest

from app.extensions import db
from app.modules.timer.models import TimerSession, TimerStatus, _utcnow

TZ_NAME = "Asia/Shanghai"


def _headers(token):
    return {
        "X-Client-Timezone": TZ_NAME,
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
    }


def _create(client, token, subject_tag="未分类"):
    return client.post("/api/v1/timer/sessions", json={"mode": "focus", "subject_tag": subject_tag}, headers=_headers(token))


def _backdate_start_at(app, session_id, seconds_ago):
    with app.app_context():
        s = db.session.get(TimerSession, session_id)
        s.start_at = _utcnow() - timedelta(seconds=seconds_ago)
        db.session.commit()


def _complete(client, token, session_id):
    return client.post(f"/api/v1/timer/sessions/{session_id}/complete", json={}, headers=_headers(token))


def _add_completed(client, token, app, subject_tag, duration):
    sid = _create(client, token, subject_tag).get_json()["data"]["session"]["id"]
    _backdate_start_at(app, sid, duration)
    _complete(client, token, sid)


def test_resume_with_missing_paused_at_returns_409(client, token, app):
    """paused 但 paused_at=None → resume 返回 409，不是 500。"""
    sid = _create(client, token).get_json()["data"]["session"]["id"]
    with app.app_context():
        s = db.session.get(TimerSession, sid)
        s.status = TimerStatus.PAUSED
        s.paused_at = None
        db.session.commit()

    resp = client.patch(f"/api/v1/timer/sessions/{sid}", json={"action": "resume"}, headers=_headers(token))
    assert resp.status_code == 409
    assert resp.get_json()["error"]["code"] == "SESSION_STATE_INVALID"


def test_stats_filter_by_subject(client, token, app):
    """stats 按 subject_tag 精确筛选。"""
    _add_completed(client, token, app, "英语", 600)
    _add_completed(client, token, app, "高数", 900)

    all_data = client.get("/api/v1/timer/stats", headers=_headers(token)).get_json()["data"]
    assert all_data["today_duration_sec"] == 1500
    assert all_data["session_count"] == 2

    ying = client.get("/api/v1/timer/stats?subject_tag=英语", headers=_headers(token)).get_json()["data"]
    assert ying["today_duration_sec"] == 600
    assert ying["session_count"] == 1
    assert ying["valid_session_count"] == 1

    gao = client.get("/api/v1/timer/stats?subject_tag=高数", headers=_headers(token)).get_json()["data"]
    assert gao["today_duration_sec"] == 900
    assert gao["session_count"] == 1


def test_month_stats_filter_by_subject(client, token, app):
    """stats/month 按 subject_tag 精确筛选（锁住 MonthStatsQuerySchema 缺字段的 bug）。"""
    _add_completed(client, token, app, "英语", 600)
    _add_completed(client, token, app, "高数", 900)

    all_data = client.get("/api/v1/timer/stats/month", headers=_headers(token)).get_json()["data"]
    assert all_data["month_duration_sec"] == 1500
    assert all_data["session_count"] == 2

    ying = client.get("/api/v1/timer/stats/month?subject_tag=英语", headers=_headers(token)).get_json()["data"]
    assert ying["month_duration_sec"] == 600
    assert ying["session_count"] == 1

    gao = client.get("/api/v1/timer/stats/month?subject_tag=高数", headers=_headers(token)).get_json()["data"]
    assert gao["month_duration_sec"] == 900
    assert gao["session_count"] == 1


def test_production_requires_secret_key(monkeypatch):
    """APP_ENV=production 且无 SECRET_KEY → create_app 抛 RuntimeError；设了就能建。"""
    from app import create_app
    from app.config import Config

    class ProductionConfig(Config):
        ENV = "production"
        SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("SECRET_KEY", raising=False)
    with pytest.raises(RuntimeError):
        create_app(ProductionConfig)

    monkeypatch.setenv("SECRET_KEY", "test-only-value")
    app = create_app(ProductionConfig)
    assert app is not None
