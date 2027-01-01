"""LOS 自动埋点测试：timer.completed / solve.wrong_added / solve.wrong_mastered / palace.item_reviewed 事件幂等落库，埋点失败不阻断主业务。"""

import pytest

from conftest import auth
from app.extensions import db
from app.modules.los.models import LosEvent


@pytest.fixture()
def seeded(app, _clean_db):
    from app.modules.account.models import UserAccount
    with app.app_context():
        db.session.add(UserAccount(id=1, phone="13800000000", status="active"))
        db.session.add(UserAccount(id=2, phone="13800000002", status="active"))
        db.session.commit()
    yield


def _events(app, user_id=1):
    with app.app_context():
        return db.session.query(LosEvent).filter_by(user_id=user_id).order_by(LosEvent.id.asc()).all()


def test_complete_session_records_timer_completed_event(client, token, app, seeded):
    r = client.post("/api/v1/timer/sessions", json={"mode": "focus"}, headers=auth(token))
    assert r.status_code == 201
    sid = r.get_json()["data"]["session"]["id"]
    assert client.post(f"/api/v1/timer/sessions/{sid}/complete", json={}, headers=auth(token)).status_code == 200

    events = _events(app)
    assert len(events) == 1
    ev = events[0]
    assert ev.event_name == "timer.completed"
    assert ev.event_id == str(sid)
    assert ev.source_module == "timer"
    assert ev.payload["subject_tag"] == "未分类"
    assert ev.payload["interrupted"] is False
    assert isinstance(ev.payload["duration_sec"], int)


def test_complete_session_idempotent_records_once(client, token, app, seeded):
    r = client.post("/api/v1/timer/sessions", json={"mode": "focus"}, headers=auth(token))
    sid = r.get_json()["data"]["session"]["id"]
    assert client.post(f"/api/v1/timer/sessions/{sid}/complete", json={}, headers=auth(token)).status_code == 200
    assert client.post(f"/api/v1/timer/sessions/{sid}/complete", json={}, headers=auth(token)).status_code == 200

    events = _events(app)
    assert len(events) == 1  # 第二次是幂等早退分支，不写事件


def test_settle_expired_records_countdown_event(client, token, app, seeded):
    from datetime import datetime, timedelta, timezone
    from app.modules.timer.models import TimerSession
    target = datetime.now(timezone.utc) + timedelta(seconds=30)
    r = client.post("/api/v1/timer/sessions", json={"mode": "countdown", "target_end_at": target.isoformat()}, headers=auth(token))
    assert r.status_code == 201
    sid = r.get_json()["data"]["session"]["id"]
    with app.app_context():
        s = db.session.get(TimerSession, sid)
        s.start_at = datetime.now(timezone.utc) - timedelta(seconds=120)
        s.target_end_at = datetime.now(timezone.utc) - timedelta(seconds=60)
        db.session.commit()
    # GET /timer/sessions 会触发 settle_expired 懒结算
    assert client.get("/api/v1/timer/sessions", headers=auth(token)).status_code == 200

    events = _events(app)
    assert len(events) == 1
    ev = events[0]
    assert ev.event_name == "timer.completed"
    assert ev.event_id == str(sid)
    assert ev.source_module == "timer"


def test_create_wrong_records_wrong_added_event(client, token, app, seeded):
    from app.modules.solve.models import SolveSession
    with app.app_context():
        s = SolveSession(user_id=1, subject_tag="数学", source="manual", question_text="1+1=?", status="solved")
        db.session.add(s)
        db.session.commit()
        sid = s.id
    r = client.post("/api/v1/solve/wrongs", json={"session_id": sid}, headers=auth(token))
    assert r.status_code == 201
    wid = r.get_json()["data"]["wrong"]["id"]

    events = _events(app)
    assert len(events) == 1
    ev = events[0]
    assert ev.event_name == "solve.wrong_added"
    assert ev.event_id == str(wid)
    assert ev.source_module == "solve"
    assert ev.payload["subject_tag"] == "数学"


def test_create_wrong_duplicate_records_no_event(client, token, app, seeded):
    from app.modules.solve.models import SolveSession
    with app.app_context():
        s = SolveSession(user_id=1, subject_tag="数学", source="manual", question_text="1+1=?", status="solved")
        db.session.add(s)
        db.session.commit()
        sid = s.id
    assert client.post("/api/v1/solve/wrongs", json={"session_id": sid}, headers=auth(token)).status_code == 201
    assert client.post("/api/v1/solve/wrongs", json={"session_id": sid}, headers=auth(token)).status_code == 409

    events = _events(app)
    assert len(events) == 1  # 重复收录 409 不写事件


def test_update_wrong_mastered_records_once(client, token, app, seeded):
    from app.modules.solve.models import SolveSession, WrongQuestion
    with app.app_context():
        s = SolveSession(user_id=1, subject_tag="数学", source="manual", question_text="1+1=?", status="solved")
        db.session.add(s)
        db.session.commit()
        w = WrongQuestion(user_id=1, session_id=s.id, question_text="1+1=?", question_hash="h1", subject_tag="数学")
        db.session.add(w)
        db.session.commit()
        wid = w.id

    assert client.patch(f"/api/v1/solve/wrongs/{wid}", json={"review_status": "mastered"}, headers=auth(token)).status_code == 200
    assert client.patch(f"/api/v1/solve/wrongs/{wid}", json={"review_status": "mastered"}, headers=auth(token)).status_code == 200

    events = _events(app)
    mastered = [e for e in events if e.event_name == "solve.wrong_mastered"]
    assert len(mastered) == 1
    assert mastered[0].event_id == str(wid)
    assert mastered[0].source_module == "solve"


def test_review_item_records_event_per_review(client, token, app, seeded):
    from app.modules.solve.models import WrongQuestion
    item = client.post("/api/v1/palace/items", json={"item_type": "frame", "grid_x": 2, "grid_y": 0}, headers=auth(token)).get_json()["data"]
    item_id = item["id"]
    with app.app_context():
        w = WrongQuestion(user_id=1, question_text="1+1=?", answer="2")
        db.session.add(w)
        db.session.commit()
        wid = w.id
    assert client.post(f"/api/v1/palace/items/{item_id}/link", json={"link_type": "wrong", "link_id": wid}, headers=auth(token)).status_code == 200
    assert client.post(f"/api/v1/palace/items/{item_id}/review", headers=auth(token)).status_code == 200
    assert client.post(f"/api/v1/palace/items/{item_id}/review", headers=auth(token)).status_code == 200

    events = _events(app)
    reviewed = [e for e in events if e.event_name == "palace.item_reviewed"]
    assert len(reviewed) == 2
    assert reviewed[0].event_id == f"{item_id}:1"
    assert reviewed[1].event_id == f"{item_id}:2"


def test_los_instrument_failure_does_not_break_business(client, token, app, seeded, monkeypatch):
    from app.modules.los import service as los_service

    def boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(los_service, "record_event", boom)

    # timer complete 仍 200
    r = client.post("/api/v1/timer/sessions", json={"mode": "focus"}, headers=auth(token))
    sid = r.get_json()["data"]["session"]["id"]
    assert client.post(f"/api/v1/timer/sessions/{sid}/complete", json={}, headers=auth(token)).status_code == 200

    # solve wrong 仍 201
    from app.modules.solve.models import SolveSession
    with app.app_context():
        s = SolveSession(user_id=1, subject_tag="数学", source="manual", question_text="1+1=?", status="solved")
        db.session.add(s)
        db.session.commit()
        sid2 = s.id
    assert client.post("/api/v1/solve/wrongs", json={"session_id": sid2}, headers=auth(token)).status_code == 201

    # palace review 仍 200
    from app.modules.solve.models import WrongQuestion
    item = client.post("/api/v1/palace/items", json={"item_type": "frame", "grid_x": 2, "grid_y": 0}, headers=auth(token)).get_json()["data"]
    item_id = item["id"]
    with app.app_context():
        w = WrongQuestion(user_id=1, question_text="1+1=?", answer="2")
        db.session.add(w)
        db.session.commit()
        wid = w.id
    assert client.post(f"/api/v1/palace/items/{item_id}/link", json={"link_type": "wrong", "link_id": wid}, headers=auth(token)).status_code == 200
    assert client.post(f"/api/v1/palace/items/{item_id}/review", headers=auth(token)).status_code == 200


def test_frontend_replay_of_backend_event_is_deduped(client, token, app, seeded):
    # 后端自动埋点先落一条 timer.completed
    r = client.post("/api/v1/timer/sessions", json={"mode": "focus"}, headers=auth(token))
    sid = r.get_json()["data"]["session"]["id"]
    assert client.post(f"/api/v1/timer/sessions/{sid}/complete", json={}, headers=auth(token)).status_code == 200

    # 前端用同一 event_name + event_id 调真实 POST /los/events 重放
    resp = client.post(
        "/api/v1/los/events",
        json={
            "event_name": "timer.completed",
            "event_id": str(sid),
            "source_module": "timer",
            "schema_version": "v1",
            "payload": {"duration_sec": 0, "interrupted": False, "subject_tag": "未分类"},
        },
        headers=auth(token),
    )
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["recorded"] is False
    assert data["duplicate"] is True

    events = _events(app)
    assert len(events) == 1  # 双端同键去重，库内仍 1 条
