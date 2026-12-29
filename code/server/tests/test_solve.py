"""solve 错题本 4 端点 + 详情读 + 跨模块归属 + question_hash 工具自测。"""

import io
import json

import pytest
from marshmallow import ValidationError
from sqlalchemy import func, text

from conftest import auth
from app.common import ai_client
from app.extensions import db
from app.modules.solve import repository
from app.modules.solve import settings as solve_settings
from app.modules.solve import service as solve_service
from app.modules.solve.models import SolveOcrRecord, SolveSession, WrongQuestion
from app.modules.solve.schemas import SolveCreateSchema
from app.modules.solve.service import get_linkable_resource, normalize_question, question_hash


@pytest.fixture()
def seeded(app, _clean_db):
    from app.modules.account.models import UserAccount
    with app.app_context():
        db.session.add(UserAccount(id=1, phone="13800000000", status="active"))
        db.session.add(UserAccount(id=2, phone="13800000002", status="active"))
        db.session.commit()
    yield


@pytest.fixture(autouse=True)
def _solve_isolated(app, tmp_path, monkeypatch):
    monkeypatch.setitem(app.config, "UPLOAD_DIR", str(tmp_path / "uploads"))
    ai_client.clear_quota_store()
    yield
    ai_client.clear_quota_store()


def _seed_session(app, user_id=1, question_text="1+1=?", **kwargs):
    defaults = dict(
        user_id=user_id,
        subject_tag="数学",
        source="manual",
        question_text=question_text,
        image_url="",
        solution_steps=["第一步", "第二步"],
        final_answer="2",
        knowledge_tags=["加法"],
        needs_review=False,
        model="",
        status="solved",
    )
    defaults.update(kwargs)
    with app.app_context():
        s = SolveSession(**defaults)
        db.session.add(s)
        db.session.commit()
        return s.id


def test_normalize_fullwidth_and_space():
    assert question_hash("Ａ") == question_hash("A")
    assert question_hash("1　2") == question_hash("1 2")


def test_normalize_superscript_not_nfkc():
    assert question_hash("x²") != question_hash("x₂")


def test_normalize_case_sensitive():
    assert question_hash("x") != question_hash("X")


def test_question_hash_64_hex():
    h = question_hash("")
    assert len(h) == 64
    assert all(c in "0123456789abcdef" for c in h)


def test_schema_strips_blank_question():
    with pytest.raises(ValidationError):
        SolveCreateSchema().load({"source": "manual", "question_text": "   "})


def test_get_session_shape(client, token, app, seeded):
    sid = _seed_session(app)
    resp = client.get(f"/api/v1/solve/sessions/{sid}", headers=auth(token))
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert set(data.keys()) == {
        "id", "subject_tag", "source", "question_text", "image_url",
        "solution_steps", "final_answer", "knowledge_tags", "needs_review", "created_at",
    }
    assert isinstance(data["needs_review"], bool)
    assert all(isinstance(x, str) for x in data["solution_steps"])
    assert all(isinstance(x, str) for x in data["knowledge_tags"])
    assert data["created_at"].endswith("Z")


def test_get_session_null_defaults(client, token, app, seeded):
    sid = _seed_session(app, solution_steps=None, final_answer=None, knowledge_tags=None)
    data = client.get(f"/api/v1/solve/sessions/{sid}", headers=auth(token)).get_json()["data"]
    assert data["solution_steps"] == []
    assert data["knowledge_tags"] == []
    assert data["final_answer"] == ""


def test_get_session_other_user(client, token, app, seeded):
    sid = _seed_session(app, user_id=2)
    resp = client.get(f"/api/v1/solve/sessions/{sid}", headers=auth(token))
    assert resp.status_code == 404
    assert resp.get_json()["error"]["code"] == "NOT_FOUND"


def test_get_session_locked(client, token, app, seeded):
    sid = _seed_session(app)
    with app.app_context():
        db.session.execute(text("UPDATE user_account SET status='locked' WHERE id=1"))
        db.session.commit()
    resp = client.get(f"/api/v1/solve/sessions/{sid}", headers=auth(token))
    assert resp.status_code == 401
    assert resp.get_json()["error"]["code"] == "UNAUTHORIZED"


def test_create_wrong_ok(client, token, app, seeded):
    sid = _seed_session(app, question_text="1+1=?", final_answer="2", knowledge_tags=["加法"], subject_tag="数学")
    resp = client.post("/api/v1/solve/wrongs", json={"session_id": sid}, headers=auth(token))
    assert resp.status_code == 201
    w = resp.get_json()["data"]["wrong"]
    assert w["answer"] == "2"
    assert w["review_status"] == "new"
    assert w["reviewed_at"] is None
    assert w["subject_tag"] == "数学"
    with app.app_context():
        wq = db.session.execute(db.select(WrongQuestion).where(WrongQuestion.user_id == 1)).scalar_one()
        assert len(wq.question_hash) == 64


def test_create_wrong_duplicate(client, token, app, seeded):
    sid = _seed_session(app)
    r1 = client.post("/api/v1/solve/wrongs", json={"session_id": sid}, headers=auth(token))
    assert r1.status_code == 201
    r2 = client.post("/api/v1/solve/wrongs", json={"session_id": sid}, headers=auth(token))
    assert r2.status_code == 409
    assert r2.get_json()["error"]["code"] == "WRONG_DUPLICATE"


def test_create_wrong_integrity_fallback(client, token, app, seeded, monkeypatch):
    sid = _seed_session(app, question_text="1+1=?", subject_tag="数学")
    h = question_hash("1+1=?")
    with app.app_context():
        db.session.add(WrongQuestion(user_id=1, session_id=sid, question_text="1+1=?", question_hash=h, subject_tag="数学", answer="2", review_status="new"))
        db.session.commit()
    monkeypatch.setattr(repository, "get_wrong_by_hash", lambda user_id, qh: None)
    resp = client.post("/api/v1/solve/wrongs", json={"session_id": sid}, headers=auth(token))
    assert resp.status_code == 409
    assert resp.get_json()["error"]["code"] == "WRONG_DUPLICATE"
    r2 = client.get("/api/v1/solve/wrongs", headers=auth(token))
    assert r2.status_code == 200


def test_create_wrong_other_session(client, token, app, seeded):
    sid = _seed_session(app, user_id=2)
    resp = client.post("/api/v1/solve/wrongs", json={"session_id": sid}, headers=auth(token))
    assert resp.status_code == 404
    assert resp.get_json()["error"]["code"] == "NOT_FOUND"


def test_create_wrong_reason_rules(client, token, app, seeded):
    sid = _seed_session(app)
    r1 = client.post("/api/v1/solve/wrongs", json={"session_id": sid}, headers=auth(token))
    assert r1.status_code == 201
    assert r1.get_json()["data"]["wrong"]["wrong_reason"] == ""

    sid2 = _seed_session(app, question_text="2+2=?")
    r2 = client.post("/api/v1/solve/wrongs", json={"session_id": sid2, "wrong_reason": "x" * 501}, headers=auth(token))
    assert r2.status_code == 422


def test_create_wrong_invalid_session_id(client, token, app, seeded):
    r1 = client.post("/api/v1/solve/wrongs", json={}, headers=auth(token))
    assert r1.status_code == 422
    r2 = client.post("/api/v1/solve/wrongs", json={"session_id": 0}, headers=auth(token))
    assert r2.status_code == 422


def test_list_wrongs_shape_and_order(client, token, app, seeded):
    sid1 = _seed_session(app, question_text="1+1=?")
    sid2 = _seed_session(app, question_text="2+2=?")
    client.post("/api/v1/solve/wrongs", json={"session_id": sid1}, headers=auth(token))
    client.post("/api/v1/solve/wrongs", json={"session_id": sid2}, headers=auth(token))
    resp = client.get("/api/v1/solve/wrongs", headers=auth(token))
    items = resp.get_json()["data"]["items"]
    assert len(items) == 2
    expected_keys = {
        "id", "session_id", "question_text", "subject_tag", "answer",
        "knowledge_tags", "wrong_reason", "review_status", "reviewed_at", "created_at",
    }
    for item in items:
        assert set(item.keys()) == expected_keys
    ids = [x["id"] for x in items]
    assert ids == sorted(ids, reverse=True)


def test_list_wrongs_filter_subject(client, token, app, seeded):
    s1 = _seed_session(app, question_text="1+1=?", subject_tag="数学")
    s2 = _seed_session(app, question_text="2+2=?", subject_tag="英语")
    client.post("/api/v1/solve/wrongs", json={"session_id": s1}, headers=auth(token))
    client.post("/api/v1/solve/wrongs", json={"session_id": s2}, headers=auth(token))
    r_all = client.get("/api/v1/solve/wrongs?subject_tag=", headers=auth(token))
    assert len(r_all.get_json()["data"]["items"]) == 2
    r_math = client.get("/api/v1/solve/wrongs?subject_tag=数学", headers=auth(token))
    items = r_math.get_json()["data"]["items"]
    assert len(items) == 1
    assert items[0]["subject_tag"] == "数学"


def test_list_wrongs_filter_review_status(client, token, app, seeded):
    s1 = _seed_session(app, question_text="1+1=?")
    s2 = _seed_session(app, question_text="2+2=?")
    w1 = client.post("/api/v1/solve/wrongs", json={"session_id": s1}, headers=auth(token)).get_json()["data"]["wrong"]
    client.post("/api/v1/solve/wrongs", json={"session_id": s2}, headers=auth(token))
    client.patch(f"/api/v1/solve/wrongs/{w1['id']}", json={"review_status": "mastered"}, headers=auth(token))
    r = client.get("/api/v1/solve/wrongs?review_status=mastered", headers=auth(token))
    items = r.get_json()["data"]["items"]
    assert len(items) == 1
    assert items[0]["review_status"] == "mastered"


def test_list_wrongs_locked(client, token, app, seeded):
    with app.app_context():
        db.session.execute(text("UPDATE user_account SET status='locked' WHERE id=1"))
        db.session.commit()
    resp = client.get("/api/v1/solve/wrongs", headers=auth(token))
    assert resp.status_code == 401


def test_update_wrong_rules(client, token, app, seeded):
    sid = _seed_session(app)
    w = client.post("/api/v1/solve/wrongs", json={"session_id": sid, "wrong_reason": "算错了"}, headers=auth(token)).get_json()["data"]["wrong"]
    wid = w["id"]
    r_empty = client.patch(f"/api/v1/solve/wrongs/{wid}", json={}, headers=auth(token))
    assert r_empty.status_code == 422
    r_clear = client.patch(f"/api/v1/solve/wrongs/{wid}", json={"wrong_reason": ""}, headers=auth(token))
    assert r_clear.status_code == 200
    assert r_clear.get_json()["data"]["wrong"]["wrong_reason"] == ""
    items = client.get("/api/v1/solve/wrongs", headers=auth(token)).get_json()["data"]["items"]
    assert items[0]["wrong_reason"] == ""


def test_update_wrong_reviewed_at(client, token, app, seeded):
    sid = _seed_session(app)
    w = client.post("/api/v1/solve/wrongs", json={"session_id": sid}, headers=auth(token)).get_json()["data"]["wrong"]
    wid = w["id"]
    r1 = client.patch(f"/api/v1/solve/wrongs/{wid}", json={"review_status": "reviewed"}, headers=auth(token))
    assert r1.get_json()["data"]["wrong"]["reviewed_at"] is not None
    r2 = client.patch(f"/api/v1/solve/wrongs/{wid}", json={"review_status": "new"}, headers=auth(token))
    assert r2.get_json()["data"]["wrong"]["reviewed_at"] is None


def test_update_delete_other_user(client, token, app, seeded):
    from app.common.auth import create_token
    sid = _seed_session(app, user_id=2)
    with app.app_context():
        other_token = create_token(2)
    w = client.post("/api/v1/solve/wrongs", json={"session_id": sid}, headers=auth(other_token)).get_json()["data"]["wrong"]
    wid = w["id"]
    r_patch = client.patch(f"/api/v1/solve/wrongs/{wid}", json={"wrong_reason": "x"}, headers=auth(token))
    assert r_patch.status_code == 404
    r_del = client.delete(f"/api/v1/solve/wrongs/{wid}", headers=auth(token))
    assert r_del.status_code == 404


def test_delete_wrong(client, token, app, seeded):
    sid = _seed_session(app)
    w = client.post("/api/v1/solve/wrongs", json={"session_id": sid}, headers=auth(token)).get_json()["data"]["wrong"]
    wid = w["id"]
    resp = client.delete(f"/api/v1/solve/wrongs/{wid}", headers=auth(token))
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["data"] == {}
    assert "meta" in body


def test_get_linkable_resource(client, token, app, seeded):
    sid = _seed_session(app, question_text="1+1=?", final_answer="2")
    w = client.post("/api/v1/solve/wrongs", json={"session_id": sid}, headers=auth(token)).get_json()["data"]["wrong"]
    wid = w["id"]
    with app.app_context():
        res = get_linkable_resource(1, "wrong", wid)
        assert res is not None
        assert set(res.keys()) == {"id", "type", "title", "content"}
        assert res["type"] == "wrong"
        assert get_linkable_resource(2, "wrong", wid) is None
        assert get_linkable_resource(1, "wrong", 0) is None
        assert get_linkable_resource(1, "wrong", -1) is None
        assert get_linkable_resource(1, "wrong", 1 << 63) is None
        assert get_linkable_resource(1, "note", wid) is None
        db.session.execute(text("UPDATE user_account SET status='locked' WHERE id=1"))
        db.session.commit()
        res2 = get_linkable_resource(1, "wrong", wid)
    assert res2 is not None and res2["type"] == "wrong"


def test_ocr_placeholder_png(client, token, app, seeded):
    raw = b"\x89PNG\r\n\x1a\n" + b"\x00" * 10
    resp = client.post("/api/v1/solve/ocr", data={"file": (io.BytesIO(raw), "q.png")}, content_type="multipart/form-data", headers=auth(token))
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert "拍照识题占位" in data["question_text"]
    assert data["image_url"].startswith("/uploads/solve/1/")
    assert data["uncertain_segments"] == ["当前为占位识别，请手动补充或修改题干"]
    with app.app_context():
        count = db.session.execute(db.select(func.count()).select_from(SolveSession)).scalar_one()
        assert count == 0


def test_ocr_subject_tag_echo(client, token, app, seeded):
    raw = b"\x89PNG\r\n\x1a\n" + b"\x00" * 10
    resp = client.post("/api/v1/solve/ocr", data={"file": (io.BytesIO(raw), "q.png"), "subject_tag": "数学"}, content_type="multipart/form-data", headers=auth(token))
    assert resp.status_code == 200
    assert "数学" in resp.get_json()["data"]["question_text"]

    # 历史别名「高数」自动映射为「数学」
    resp_alias = client.post("/api/v1/solve/ocr", data={"file": (io.BytesIO(raw), "q.png"), "subject_tag": "高数"}, content_type="multipart/form-data", headers=auth(token))
    assert resp_alias.status_code == 200
    assert "数学" in resp_alias.get_json()["data"]["question_text"]


def test_solve_unifies_subject_tag_on_write_and_filter(client, token, app, seeded):
    """解题与错题本遵循 9 科字典：「高数」映射「数学」、未知写入降级「未分类」、未知筛选不误捞「未分类」。"""
    r1 = client.post(
        "/api/v1/solve/sessions",
        json={"source": "manual", "question_text": "求导 x^2", "subject_tag": "高数"},
        headers=auth(token),
    )
    assert r1.status_code == 200
    sid1 = [json.loads(x) for x in r1.get_data(as_text=True).splitlines() if x.strip()][-1]["data"]["session_id"]
    d1 = client.get(f"/api/v1/solve/sessions/{sid1}", headers=auth(token)).get_json()["data"]
    assert d1["subject_tag"] == "数学"

    r2 = client.post(
        "/api/v1/solve/sessions",
        json={"source": "manual", "question_text": "未知学科题", "subject_tag": "火星文"},
        headers=auth(token),
    )
    assert r2.status_code == 200
    sid2 = [json.loads(x) for x in r2.get_data(as_text=True).splitlines() if x.strip()][-1]["data"]["session_id"]
    d2 = client.get(f"/api/v1/solve/sessions/{sid2}", headers=auth(token)).get_json()["data"]
    assert d2["subject_tag"] == "未分类"

    # subject_tag 显式传 null 静默降级为「未分类」，不报 422（与 timer / brain 口径一致）
    r3 = client.post(
        "/api/v1/solve/sessions",
        json={"source": "manual", "question_text": "null 学科题", "subject_tag": None},
        headers=auth(token),
    )
    assert r3.status_code == 200
    sid3 = [json.loads(x) for x in r3.get_data(as_text=True).splitlines() if x.strip()][-1]["data"]["session_id"]
    assert client.get(f"/api/v1/solve/sessions/{sid3}", headers=auth(token)).get_json()["data"]["subject_tag"] == "未分类"

    w1 = client.post("/api/v1/solve/wrongs", json={"session_id": sid1}, headers=auth(token))
    w2 = client.post("/api/v1/solve/wrongs", json={"session_id": sid2}, headers=auth(token))
    assert w1.status_code == 201 and w1.get_json()["data"]["wrong"]["subject_tag"] == "数学"
    assert w2.status_code == 201 and w2.get_json()["data"]["wrong"]["subject_tag"] == "未分类"

    # 筛选「高数」等价于「数学」；筛选「火星文」返回空集，不误返回「未分类」
    assert len(client.get("/api/v1/solve/wrongs?subject_tag=高数", headers=auth(token)).get_json()["data"]["items"]) == 1
    assert len(client.get("/api/v1/solve/wrongs?subject_tag=数学", headers=auth(token)).get_json()["data"]["items"]) == 1
    assert len(client.get("/api/v1/solve/wrongs?subject_tag=未分类", headers=auth(token)).get_json()["data"]["items"]) == 1
    assert len(client.get("/api/v1/solve/wrongs?subject_tag=火星文", headers=auth(token)).get_json()["data"]["items"]) == 0


def test_ocr_missing_file(client, token, app, seeded):
    resp = client.post("/api/v1/solve/ocr", data={}, content_type="multipart/form-data", headers=auth(token))
    assert resp.status_code == 422
    assert resp.get_json()["error"]["code"] == "VALIDATION_ERROR"


def test_ocr_empty_file(client, token, app, seeded):
    resp = client.post("/api/v1/solve/ocr", data={"file": (io.BytesIO(b""), "q.png")}, content_type="multipart/form-data", headers=auth(token))
    assert resp.status_code == 422
    assert resp.get_json()["error"]["code"] == "VALIDATION_ERROR"


def test_ocr_bad_ext(client, token, app, seeded):
    resp = client.post("/api/v1/solve/ocr", data={"file": (io.BytesIO(b"hello"), "q.txt")}, content_type="multipart/form-data", headers=auth(token))
    assert resp.status_code == 422
    assert resp.get_json()["error"]["code"] == "VALIDATION_ERROR"


def test_ocr_magic_mismatch(client, token, app, seeded):
    resp = client.post("/api/v1/solve/ocr", data={"file": (io.BytesIO(b"GIF89a......"), "q.png")}, content_type="multipart/form-data", headers=auth(token))
    assert resp.status_code == 422
    assert resp.get_json()["error"]["code"] == "VALIDATION_ERROR"


def test_ocr_too_large(client, token, app, seeded, monkeypatch):
    monkeypatch.setitem(app.config, "SOLVE_MAX_IMAGE_BYTES", 1024)
    raw = b"\x89PNG\r\n\x1a\n" + b"\x00" * 2000
    resp = client.post("/api/v1/solve/ocr", data={"file": (io.BytesIO(raw), "q.png")}, content_type="multipart/form-data", headers=auth(token))
    assert resp.status_code == 413
    assert resp.get_json()["error"]["code"] == "FILE_TOO_LARGE"


def test_ocr_locked(client, token, app, seeded):
    with app.app_context():
        db.session.execute(text("UPDATE user_account SET status='locked' WHERE id=1"))
        db.session.commit()
    raw = b"\x89PNG\r\n\x1a\n" + b"\x00" * 10
    resp = client.post("/api/v1/solve/ocr", data={"file": (io.BytesIO(raw), "q.png")}, content_type="multipart/form-data", headers=auth(token))
    assert resp.status_code == 401
    assert resp.get_json()["error"]["code"] == "UNAUTHORIZED"


def test_ocr_no_quota(client, token, app, seeded, monkeypatch):
    monkeypatch.setattr(ai_client, "check_and_consume_quota", lambda *a, **k: pytest.fail("OCR 不应扣 AI 额度"))
    raw = b"\x89PNG\r\n\x1a\n" + b"\x00" * 10
    resp = client.post("/api/v1/solve/ocr", data={"file": (io.BytesIO(raw), "q.png")}, content_type="multipart/form-data", headers=auth(token))
    assert resp.status_code == 200


def test_stream_solved_and_detail(client, token, app, seeded, monkeypatch):
    full_text = (
        "【解题步骤】\n1. 设 x\n2. 移项得 x=1\n\n"
        "【最终答案】\nx=1\n\n"
        "【知识点】\n一元一次方程\n\n"
        "【是否需核对】\n否\n"
    )
    third = len(full_text) // 3
    chunks = [full_text[i:i + third] for i in range(0, len(full_text), third)]
    monkeypatch.setattr(ai_client, "stream_chat", lambda *a, **k: iter(chunks))
    resp = client.post("/api/v1/solve/sessions", json={"source": "manual", "question_text": "x+1=2", "subject_tag": "数学"}, headers=auth(token))
    assert resp.status_code == 200
    lines = [json.loads(x) for x in resp.get_data(as_text=True).splitlines() if x.strip()]
    deltas = [x for x in lines if x["type"] == "delta"]
    dones = [x for x in lines if x["type"] == "done"]
    assert len(deltas) >= 1
    assert len(dones) == 1
    assert dones[0]["data"]["session_id"] > 0
    sid = dones[0]["data"]["session_id"]
    detail = client.get(f"/api/v1/solve/sessions/{sid}", headers=auth(token)).get_json()["data"]
    assert set(detail.keys()) == {
        "id", "subject_tag", "source", "question_text", "image_url",
        "solution_steps", "final_answer", "knowledge_tags", "needs_review", "created_at",
    }
    assert detail["solution_steps"] == ["设 x", "移项得 x=1"]
    assert detail["final_answer"] == "x=1"
    assert detail["knowledge_tags"] == ["一元一次方程"]
    assert detail["needs_review"] is False
    assert detail["subject_tag"] == "数学"
    assert detail["source"] == "manual"
    assert detail["created_at"].endswith("Z")


def test_stream_mock_default_parseable(client, token, app, seeded):
    resp = client.post("/api/v1/solve/sessions", json={"source": "manual", "question_text": "1+1=?"}, headers=auth(token))
    assert resp.status_code == 200
    lines = [json.loads(x) for x in resp.get_data(as_text=True).splitlines() if x.strip()]
    dones = [x for x in lines if x["type"] == "done"]
    assert len(dones) == 1
    sid = dones[0]["data"]["session_id"]
    detail = client.get(f"/api/v1/solve/sessions/{sid}", headers=auth(token)).get_json()["data"]
    assert detail["solution_steps"]
    assert detail["final_answer"]
    assert detail["needs_review"] is True
    with app.app_context():
        rec = db.session.execute(db.select(SolveSession).where(SolveSession.id == sid)).scalar_one()
        assert rec.model == solve_settings.solve_llm_model()


def test_stream_empty_reply_502(client, token, app, seeded, monkeypatch):
    monkeypatch.setattr(ai_client, "stream_chat", lambda *a, **k: iter([]))
    resp = client.post("/api/v1/solve/sessions", json={"source": "manual", "question_text": "1+1=?"}, headers=auth(token))
    assert resp.status_code == 502
    assert resp.get_json()["error"]["code"] == "STREAM_INTERRUPTED"
    with app.app_context():
        count = db.session.execute(db.select(func.count()).select_from(SolveSession)).scalar_one()
        assert count == 0


def test_stream_interrupt_midway(client, token, app, seeded, monkeypatch):
    def gen():
        yield "第一片"
        raise ai_client.AIClientError()
    monkeypatch.setattr(ai_client, "stream_chat", lambda *a, **k: gen())
    resp = client.post("/api/v1/solve/sessions", json={"source": "manual", "question_text": "1+1=?"}, headers=auth(token))
    assert resp.status_code == 200
    lines = [json.loads(x) for x in resp.get_data(as_text=True).splitlines() if x.strip()]
    assert "error" in lines[-1]
    assert lines[-1]["error"]["code"] == "STREAM_INTERRUPTED"
    assert not any(x.get("type") == "done" for x in lines)
    with app.app_context():
        count = db.session.execute(db.select(func.count()).select_from(SolveSession)).scalar_one()
        assert count == 0


def test_stream_quota_429(client, token, app, seeded):
    app.config["AI_DAILY_QUOTA_PER_USER"] = 1
    r1 = client.post("/api/v1/solve/sessions", json={"source": "manual", "question_text": "1+1=?"}, headers=auth(token))
    assert r1.status_code == 200
    r2 = client.post("/api/v1/solve/sessions", json={"source": "manual", "question_text": "1+1=?"}, headers=auth(token))
    assert r2.status_code == 429
    assert r2.get_json()["error"]["code"] == "AI_QUOTA_EXCEEDED"


def test_stream_blank_question_422(client, token, app, seeded):
    resp = client.post("/api/v1/solve/sessions", json={"source": "manual", "question_text": "   "}, headers=auth(token))
    assert resp.status_code == 422


def test_stream_image_url_relative(client, token, app, seeded, monkeypatch):
    full_text = "【解题步骤】\n1. 步骤\n\n【最终答案】\n答案\n\n【知识点】\n数学\n\n【是否需核对】\n是\n"
    monkeypatch.setattr(ai_client, "stream_chat", lambda *a, **k: iter([full_text]))
    resp = client.post("/api/v1/solve/sessions", json={"source": "manual", "question_text": "1+1=?", "image_url": "/uploads/solve/1/a.png"}, headers=auth(token))
    lines = [json.loads(x) for x in resp.get_data(as_text=True).splitlines() if x.strip()]
    sid = lines[-1]["data"]["session_id"]
    detail = client.get(f"/api/v1/solve/sessions/{sid}", headers=auth(token)).get_json()["data"]
    assert detail["image_url"] == "/uploads/solve/1/a.png"


def test_parse_sections_unit():
    text = (
        "【解题步骤】\n1. 读取条件\n2. 代入公式\n\n"
        "【最终答案】\nx=1\n\n"
        "【知识点】\n一元一次方程、方程、一元一次方程\n\n"
        "【是否需核对】\n否\n"
    )
    parsed = solve_service._parse_solution(text, "数学")
    assert parsed["solution_steps"] == ["读取条件", "代入公式"]
    assert parsed["final_answer"] == "x=1"
    assert parsed["knowledge_tags"] == ["一元一次方程", "方程"]
    assert parsed["needs_review"] is False


def test_parse_fallback_no_marks():
    text = "这是第一段。\n\n这是第二段。\n\n这是最后答案。"
    parsed = solve_service._parse_solution(text, "数学")
    assert parsed["solution_steps"]
    assert parsed["final_answer"] == "这是最后答案。"
    assert parsed["knowledge_tags"] == ["数学"]
    assert parsed["needs_review"] is True


def test_parse_steps_cap_20():
    paragraphs = [f"第{i}段" for i in range(1, 26)]
    text = "\n\n".join(paragraphs)
    parsed = solve_service._parse_solution(text, "")
    assert len(parsed["solution_steps"]) == 20
    assert "第25段" in parsed["solution_steps"][-1]


def test_parse_tags_dedupe_max5():
    text = (
        "【解题步骤】\n1. 步骤\n\n"
        "【最终答案】\n答案\n\n"
        "【知识点】\n标签1、标签2、标签3、标签4、标签5、标签6、标签1\n\n"
        "【是否需核对】\n否\n"
    )
    parsed = solve_service._parse_solution(text, "")
    assert len(parsed["knowledge_tags"]) == 5


def test_parse_needs_review_edges():
    base = "【解题步骤】\n1. 步骤\n\n【最终答案】\n答案\n\n【知识点】\n数学\n\n【是否需核对】\n{review}\n"
    assert solve_service._parse_solution(base.format(review="是"), "")["needs_review"] is True
    assert solve_service._parse_solution(base.format(review="否"), "")["needs_review"] is False
    no_review = "【解题步骤】\n1. 步骤\n\n【最终答案】\n答案\n\n【知识点】\n数学\n"
    assert solve_service._parse_solution(no_review, "")["needs_review"] is True
    uncertain = base.format(review="否，但存在不确定条件")
    assert solve_service._parse_solution(uncertain, "")["needs_review"] is True


def test_parse_review_not_fulltext():
    text = (
        "【解题步骤】\n1. 步骤\n\n"
        "【最终答案】\n若信息不足，请补充题干\n\n"
        "【知识点】\n数学\n\n"
        "【是否需核对】\n否\n"
    )
    parsed = solve_service._parse_solution(text, "")
    assert parsed["needs_review"] is False


def test_list_wrongs_empty_review_status(client, token, app, seeded):
    s1 = _seed_session(app, question_text="1+1=?")
    s2 = _seed_session(app, question_text="2+2=?")
    client.post("/api/v1/solve/wrongs", json={"session_id": s1}, headers=auth(token))
    client.post("/api/v1/solve/wrongs", json={"session_id": s2}, headers=auth(token))
    resp = client.get("/api/v1/solve/wrongs?review_status=", headers=auth(token))
    assert resp.status_code == 200
    assert len(resp.get_json()["data"]["items"]) == 2


def test_list_wrongs_blank_filters(client, token, app, seeded):
    s1 = _seed_session(app, question_text="1+1=?")
    s2 = _seed_session(app, question_text="2+2=?")
    client.post("/api/v1/solve/wrongs", json={"session_id": s1}, headers=auth(token))
    client.post("/api/v1/solve/wrongs", json={"session_id": s2}, headers=auth(token))
    resp = client.get("/api/v1/solve/wrongs?subject_tag=&review_status=  ", headers=auth(token))
    assert resp.status_code == 200
    assert len(resp.get_json()["data"]["items"]) == 2


def test_create_wrong_session_id_overflow(client, token, app, seeded):
    resp = client.post("/api/v1/solve/wrongs", json={"session_id": 2 ** 63}, headers=auth(token))
    assert resp.status_code == 422
    assert resp.get_json()["error"]["code"] == "VALIDATION_ERROR"


def test_wrong_id_overflow_routes(client, token, app, seeded):
    r1 = client.patch(f"/api/v1/solve/wrongs/{2 ** 63}", json={"wrong_reason": "x"}, headers=auth(token))
    assert r1.status_code == 404
    assert r1.get_json()["error"]["code"] == "NOT_FOUND"
    r2 = client.delete(f"/api/v1/solve/wrongs/{2 ** 63}", headers=auth(token))
    assert r2.status_code == 404
    assert r2.get_json()["error"]["code"] == "NOT_FOUND"


def test_settings_llm_model_fallback(app, monkeypatch):
    monkeypatch.delenv("SOLVE_LLM_MODEL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.delenv("SOLVE_LLM_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("LLM_TIMEOUT_SECONDS", raising=False)
    with app.app_context():
        monkeypatch.setitem(app.config, "LLM_MODEL", "m-global")
        assert solve_settings.solve_llm_model() == "m-global"
        monkeypatch.setitem(app.config, "SOLVE_LLM_MODEL", "m-solve")
        assert solve_settings.solve_llm_model() == "m-solve"
        monkeypatch.setitem(app.config, "LLM_TIMEOUT_SECONDS", 12)
        assert solve_settings.solve_llm_timeout_seconds() == 12.0


def test_ocr_provider_real_calls_vision_extract(client, token, app, seeded, monkeypatch):
    from pathlib import Path
    calls = {"n": 0}

    def fake_vision(image_bytes, **kwargs):
        calls["n"] += 1
        calls["user_id"] = kwargs.get("user_id")
        return "已知函数 $f(x)=x^2$，求 $f'(x)$"

    monkeypatch.setattr(solve_settings, "ocr_provider", lambda: "real")
    monkeypatch.setattr(ai_client, "vision_extract", fake_vision)
    raw = b"\x89PNG\r\n\x1a\n" + b"\x00" * 10
    resp = client.post("/api/v1/solve/ocr", data={"file": (io.BytesIO(raw), "q.png")}, content_type="multipart/form-data", headers=auth(token))
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["question_text"] == "已知函数 $f(x)=x^2$，求 $f'(x)$"
    assert data["image_url"].startswith("/uploads/solve/1/")
    assert data["uncertain_segments"] == []
    assert calls["n"] == 1
    assert calls["user_id"] == 1
    upload_dir = Path(app.config["UPLOAD_DIR"])
    files = [p for p in upload_dir.rglob("*") if p.is_file()] if upload_dir.exists() else []
    assert len(files) == 1
    with app.app_context():
        cnt = db.session.execute(db.select(func.count()).select_from(SolveOcrRecord)).scalar_one()
        assert cnt == 1


def test_ocr_cache_dedup_second_request_not_call_vision(client, token, app, seeded, monkeypatch):
    calls = {"n": 0}

    def fake_vision(image_bytes, **kwargs):
        calls["n"] += 1
        return "识别结果甲"

    monkeypatch.setattr(solve_settings, "ocr_provider", lambda: "real")
    monkeypatch.setattr(ai_client, "vision_extract", fake_vision)
    raw = b"\x89PNG\r\n\x1a\n" + b"\x00" * 10
    r1 = client.post("/api/v1/solve/ocr", data={"file": (io.BytesIO(raw), "q.png")}, content_type="multipart/form-data", headers=auth(token))
    assert r1.status_code == 200
    r2 = client.post("/api/v1/solve/ocr", data={"file": (io.BytesIO(raw), "q.png")}, content_type="multipart/form-data", headers=auth(token))
    assert r2.status_code == 200
    assert r2.get_json()["data"]["question_text"] == "识别结果甲"
    assert calls["n"] == 1
    with app.app_context():
        cnt = db.session.execute(db.select(func.count()).select_from(SolveOcrRecord)).scalar_one()
        assert cnt == 1


def test_ocr_cache_cross_user_isolated(client, token, app, seeded, monkeypatch):
    from app.common.auth import create_token
    calls = {"n": 0}

    def fake_vision(image_bytes, **kwargs):
        calls["n"] += 1
        return "识别结果乙"

    monkeypatch.setattr(solve_settings, "ocr_provider", lambda: "real")
    monkeypatch.setattr(ai_client, "vision_extract", fake_vision)
    raw = b"\x89PNG\r\n\x1a\n" + b"\x00" * 10
    r1 = client.post("/api/v1/solve/ocr", data={"file": (io.BytesIO(raw), "q.png")}, content_type="multipart/form-data", headers=auth(token))
    assert r1.status_code == 200
    with app.app_context():
        other_token = create_token(2)
    r2 = client.post("/api/v1/solve/ocr", data={"file": (io.BytesIO(raw), "q.png")}, content_type="multipart/form-data", headers=auth(other_token))
    assert r2.status_code == 200
    assert calls["n"] == 2
    with app.app_context():
        cnt = db.session.execute(db.select(func.count()).select_from(SolveOcrRecord)).scalar_one()
        assert cnt == 2


def test_parse_tags_skip_uncategorized():
    text = "【解题步骤】\n1. 步骤\n\n【最终答案】\n答案\n\n【是否需核对】\n否\n"
    parsed = solve_service._parse_solution(text, "未分类")
    assert parsed["knowledge_tags"] == []


def test_parse_steps_cap_20_split():
    lines = "\n".join(f"{i}. 步骤{i}" for i in range(1, 26))
    text = f"【解题步骤】\n{lines}\n\n【最终答案】\n答案\n\n【知识点】\n数学\n\n【是否需核对】\n否\n"
    parsed = solve_service._parse_solution(text, "")
    assert len(parsed["solution_steps"]) == 20


def test_parse_recite_title_needs_review():
    """正文复述标题（非行首、无真正段落标题）→ 回退 find 命中，needs_review=True。"""
    text = "下面按【解题步骤】和【最终答案】解答：\n1. 第一步\n2. 第二步\n\n最终答案是 x=1"
    parsed = solve_service._parse_solution(text, "数学")
    assert parsed["needs_review"] is True


def test_parse_inline_mention_not_truncate():
    """解题步骤正文顺口提到【知识点】不应截断步骤；各段行首标题齐全时 needs_review=False。"""
    text = (
        "【解题步骤】\n"
        "1. 先结合【知识点】分析方程\n"
        "2. 移项得 x = 1\n\n"
        "【最终答案】\nx=1\n\n"
        "【知识点】\n一元一次方程\n\n"
        "【是否需核对】\n否\n"
    )
    parsed = solve_service._parse_solution(text, "数学")
    assert parsed["solution_steps"] == ["先结合【知识点】分析方程", "移项得 x = 1"]
    assert parsed["final_answer"] == "x=1"
    assert parsed["needs_review"] is False


def test_parse_steps_without_answer():
    """有【解题步骤】但无【最终答案】→ final_answer 为提示语且 needs_review=True。"""
    text = "【解题步骤】\n1. 第一步\n2. 第二步\n\n【知识点】\n数学\n\n【是否需核对】\n否\n"
    parsed = solve_service._parse_solution(text, "数学")
    assert parsed["final_answer"] == "（解答生成未完整，请核对步骤或重新求解）"
    assert parsed["needs_review"] is True


def test_normalize_space_negative_cases():
    """空格归一化：区分 1 2/3 vs 12/3、every day vs everyday、print("a b") vs print("ab")；x² + 1 = 0 仍相等。"""
    assert question_hash("求 1 2/3 的倒数") != question_hash("求 12/3 的倒数")
    assert question_hash("every day") != question_hash("everyday")
    assert question_hash('print("a b")') != question_hash('print("ab")')
    assert question_hash("求 x² + 1 = 0") == question_hash("求x²+1=0")


def test_stream_image_url_invalid_422(client, token, app, seeded):
    """image_url 跨用户 / 外部地址 / 路径穿越 → 422。"""
    for bad in (
        "/uploads/solve/2/a.png",
        "http://evil.com/a.png",
        "/uploads/solve/1/../../etc/passwd",
    ):
        resp = client.post("/api/v1/solve/sessions", json={"source": "manual", "question_text": "1+1=?", "image_url": bad}, headers=auth(token))
        assert resp.status_code == 422, bad
        assert resp.get_json()["error"]["code"] == "VALIDATION_ERROR"


def test_update_wrong_empty_object_422(client, token, app, seeded):
    """PATCH /solve/wrongs/{id} 空对象 → 422。"""
    sid = _seed_session(app, question_text="1+1=?")
    w = client.post("/api/v1/solve/wrongs", json={"session_id": sid}, headers=auth(token)).get_json()["data"]["wrong"]
    resp = client.patch(f"/api/v1/solve/wrongs/{w['id']}", json={}, headers=auth(token))
    assert resp.status_code == 422
    assert resp.get_json()["error"]["code"] == "VALIDATION_ERROR"


def test_list_sessions_pagination(client, token, app, seeded):
    """解题历史按 id 倒序分页，仅本人可见。"""
    s1 = _seed_session(app, user_id=1, question_text="q1")
    s2 = _seed_session(app, user_id=1, question_text="q2")
    s3 = _seed_session(app, user_id=1, question_text="q3")
    _seed_session(app, user_id=2, question_text="other")

    resp = client.get("/api/v1/solve/sessions?page=1&page_size=2", headers=auth(token))
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["total"] == 3
    assert data["page"] == 1
    assert [x["id"] for x in data["items"]] == [s3, s2]

    resp2 = client.get("/api/v1/solve/sessions?page=2&page_size=2", headers=auth(token))
    data2 = resp2.get_json()["data"]
    assert [x["id"] for x in data2["items"]] == [s1]


def test_list_sessions_summary_shape(client, token, app, seeded):
    """列表条目为精简摘要 7 键；详情读仍为全量 10 键。"""
    sid = _seed_session(app, user_id=1, question_text="1+1=?")
    resp = client.get("/api/v1/solve/sessions", headers=auth(token))
    assert resp.status_code == 200
    item = resp.get_json()["data"]["items"][0]
    assert set(item.keys()) == {"id", "subject_tag", "source", "question_text", "image_url", "needs_review", "created_at"}

    detail = client.get(f"/api/v1/solve/sessions/{sid}", headers=auth(token)).get_json()["data"]
    assert {"solution_steps", "final_answer", "knowledge_tags"}.issubset(set(detail.keys()))


def test_list_sessions_subject_filter(client, token, app, seeded):
    """科目筛选：高数→数学 命中；未知值透传不降级为未分类；显式筛未分类命中。"""
    _seed_session(app, user_id=1, question_text="q1", subject_tag="数学")
    _seed_session(app, user_id=1, question_text="q2", subject_tag="英语")
    _seed_session(app, user_id=1, question_text="q3", subject_tag="未分类")
    resp = client.get("/api/v1/solve/sessions?subject_tag=高数", headers=auth(token))
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["total"] == 1
    assert data["items"][0]["subject_tag"] == "数学"

    # 未知科目原样透传、不降级捞出「未分类」（仓储为纯等值查询）
    r_unknown = client.get("/api/v1/solve/sessions?subject_tag=火星文", headers=auth(token))
    assert r_unknown.status_code == 200
    assert r_unknown.get_json()["data"]["total"] == 0
    assert r_unknown.get_json()["data"]["items"] == []
    # 显式筛「未分类」仍能命中
    r_uncat = client.get("/api/v1/solve/sessions?subject_tag=未分类", headers=auth(token))
    assert r_uncat.status_code == 200
    assert r_uncat.get_json()["data"]["total"] == 1
    assert r_uncat.get_json()["data"]["items"][0]["subject_tag"] == "未分类"


def test_list_wrongs_pagination(client, token, app, seeded):
    """错题列表分页 total/page，items 形状不变。"""
    for q in ("1+1=?", "2+2=?", "3+3=?"):
        sid = _seed_session(app, question_text=q)
        client.post("/api/v1/solve/wrongs", json={"session_id": sid}, headers=auth(token))
    resp = client.get("/api/v1/solve/wrongs?page=1&page_size=2", headers=auth(token))
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["total"] == 3
    assert data["page"] == 1
    assert len(data["items"]) == 2
    assert set(data["items"][0].keys()) == {
        "id", "session_id", "question_text", "subject_tag", "answer",
        "knowledge_tags", "wrong_reason", "review_status", "reviewed_at", "created_at",
    }


def test_list_wrongs_backward_compat(client, token, app, seeded):
    """不传分页仍 200，items 形状不变（仅新增 total/page）。"""
    sid = _seed_session(app, question_text="1+1=?")
    client.post("/api/v1/solve/wrongs", json={"session_id": sid}, headers=auth(token))
    resp = client.get("/api/v1/solve/wrongs", headers=auth(token))
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert "items" in data and "total" in data and "page" in data
    assert len(data["items"]) == 1


def test_list_pagination_validation(client, token, app, seeded):
    """page<1 / page_size<1 / page_size>50 → 422。"""
    for qs in ("page=0", "page_size=0", "page_size=51"):
        resp = client.get(f"/api/v1/solve/sessions?{qs}", headers=auth(token))
        assert resp.status_code == 422, qs
        assert resp.get_json()["error"]["code"] == "VALIDATION_ERROR"


def test_list_page_upper_bound(client, token, app, seeded):
    """page 超上限 10000 或超大整数 → 422（修复前超大 page 会 500）；page=10000 合法 200。"""
    for path in ("/api/v1/solve/sessions", "/api/v1/solve/wrongs"):
        for qs in ("page=10001", "page=99999999999999999999"):
            resp = client.get(f"{path}?{qs}", headers=auth(token))
            assert resp.status_code == 422, (path, qs)
            assert resp.get_json()["error"]["code"] == "VALIDATION_ERROR"
        resp = client.get(f"{path}?page=10000", headers=auth(token))
        assert resp.status_code == 200, path


def test_solve_llm_model_64_not_truncated(app, monkeypatch):
    """solve_llm_model 64 字符以内不截断。"""
    monkeypatch.delenv("SOLVE_LLM_MODEL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    with app.app_context():
        monkeypatch.setitem(app.config, "LLM_MODEL", "m" * 64)
        assert solve_settings.solve_llm_model() == "m" * 64


def test_hints_first_request_creates_hinting_draft(client, token, app, seeded):
    """首次请求：生成三层、建 status='hinting' 草稿；回包 {session_id, level, hint, total_levels:3}，hint 非空。"""
    resp = client.post("/api/v1/solve/hints", json={"question_text": "x+1=2", "level": 1}, headers=auth(token))
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert set(data.keys()) == {"session_id", "level", "hint", "total_levels"}
    assert data["level"] == 1
    assert data["total_levels"] == 3
    assert data["hint"]
    assert data["session_id"] > 0
    with app.app_context():
        rec = db.session.get(SolveSession, data["session_id"])
        assert rec.status == "hinting"
        assert isinstance(rec.hints, list) and len(rec.hints) == 3
        assert all(isinstance(x, str) and x for x in rec.hints)


def test_hints_cache_no_second_llm_call(client, token, app, seeded, monkeypatch):
    """二次请求（带 session_id）命中缓存：不再次调 complete_chat，不重复扣 llm 额度。"""
    calls = {"n": 0}
    three = ["审题提示一", "公式提示二", "点拨提示三"]

    def fake_complete(messages, **kwargs):
        calls["n"] += 1
        return json.dumps(three, ensure_ascii=False)

    monkeypatch.setattr(ai_client, "complete_chat", fake_complete)
    r1 = client.post("/api/v1/solve/hints", json={"question_text": "x+1=2", "level": 1}, headers=auth(token))
    assert r1.status_code == 200
    sid = r1.get_json()["data"]["session_id"]
    assert calls["n"] == 1

    r2 = client.post("/api/v1/solve/hints", json={"session_id": sid, "level": 2}, headers=auth(token))
    assert r2.status_code == 200
    assert r2.get_json()["data"]["hint"] == "公式提示二"
    assert calls["n"] == 1  # 缓存读库，不重复调 LLM


def test_hints_solved_session_miss_backfills_hints(client, token, app, seeded, monkeypatch):
    """solved 老会话无 hints：后续态未命中 → 调 LLM 生成并回填既有会话（status 不变），回填后命中缓存不再调 LLM。"""
    sid = _seed_session(app, user_id=1, question_text="x+1=2")
    calls = {"n": 0}
    three = ["审题一", "搭桥二", "点拨三"]

    def fake_complete(messages, **kwargs):
        calls["n"] += 1
        return json.dumps(three, ensure_ascii=False)

    monkeypatch.setattr(ai_client, "complete_chat", fake_complete)

    r1 = client.post("/api/v1/solve/hints", json={"session_id": sid, "level": 2}, headers=auth(token))
    assert r1.status_code == 200
    data = r1.get_json()["data"]
    assert data["hint"] == "搭桥二"
    assert data["total_levels"] == 3
    assert calls["n"] == 1

    with app.app_context():
        rec = db.session.get(SolveSession, sid)
        assert rec.status == "solved"
        assert isinstance(rec.hints, list) and len(rec.hints) == 3
        assert all(isinstance(x, str) and x for x in rec.hints)
        assert rec.hints == three

    r2 = client.post("/api/v1/solve/hints", json={"session_id": sid, "level": 3}, headers=auth(token))
    assert r2.status_code == 200
    assert r2.get_json()["data"]["hint"] == "点拨三"
    assert calls["n"] == 1  # 回填后命中缓存，不再调 LLM


def test_hints_mock_branch_deterministic_no_answer(client, token, app, seeded):
    """mock 分支：三层确定性非空、前两层不含答案数值；三层落库。"""
    resp = client.post("/api/v1/solve/hints", json={"question_text": "x+1=2", "level": 1}, headers=auth(token))
    assert resp.status_code == 200
    sid = resp.get_json()["data"]["session_id"]
    with app.app_context():
        rec = db.session.get(SolveSession, sid)
        assert rec.hints == solve_service.SOLVE_HINTS_MOCK
        assert all(isinstance(x, str) and x for x in rec.hints)
        assert not any(ch.isdigit() for ch in rec.hints[0] + rec.hints[1])


def test_hints_validation_and_ownership(client, token, app, seeded):
    """校验：level 越界 / 两态都缺 / 两态混传 → 422；他人与不存在 session_id → 404。"""
    # level=4 → 422
    r = client.post("/api/v1/solve/hints", json={"question_text": "x+1=2", "level": 4}, headers=auth(token))
    assert r.status_code == 422
    # session_id 与 question_text 都缺 → 422
    r = client.post("/api/v1/solve/hints", json={"level": 1}, headers=auth(token))
    assert r.status_code == 422
    # 两态混传 → 422
    r = client.post("/api/v1/solve/hints", json={"session_id": 1, "question_text": "x+1=2", "level": 1}, headers=auth(token))
    assert r.status_code == 422
    # 不存在 session_id → 404
    r = client.post("/api/v1/solve/hints", json={"session_id": 999999, "level": 1}, headers=auth(token))
    assert r.status_code == 404
    # 他人 solved 会话 → 404
    sid = _seed_session(app, user_id=2)
    r = client.post("/api/v1/solve/hints", json={"session_id": sid, "level": 1}, headers=auth(token))
    assert r.status_code == 404


def test_hints_parse_fail_no_insert(client, token, app, seeded, monkeypatch):
    """模型返回非法 JSON → 502，且不落 hinting 草稿。"""
    monkeypatch.setattr(ai_client, "complete_chat", lambda *a, **k: "这不是 JSON")
    resp = client.post("/api/v1/solve/hints", json={"question_text": "x+1=2", "level": 1}, headers=auth(token))
    assert resp.status_code == 502
    with app.app_context():
        cnt = db.session.execute(db.select(func.count()).select_from(SolveSession)).scalar_one()
        assert cnt == 0


def test_hints_subject_tag_normalized(client, token, app, seeded):
    """首次传 subject_tag='高数' → 落库归一为「数学」。"""
    resp = client.post("/api/v1/solve/hints", json={"question_text": "求导 x^2", "subject_tag": "高数", "level": 1}, headers=auth(token))
    assert resp.status_code == 200
    sid = resp.get_json()["data"]["session_id"]
    with app.app_context():
        rec = db.session.get(SolveSession, sid)
        assert rec.subject_tag == "数学"


def test_hints_draft_isolated_from_list_detail_wrong(client, token, app, seeded):
    """hinting 草稿不进历史列表、不可读详情、不可收入错题本。"""
    resp = client.post("/api/v1/solve/hints", json={"question_text": "x+1=2", "level": 1}, headers=auth(token))
    assert resp.status_code == 200
    sid = resp.get_json()["data"]["session_id"]

    lst = client.get("/api/v1/solve/sessions", headers=auth(token)).get_json()["data"]
    assert all(x["id"] != sid for x in lst["items"])

    assert client.get(f"/api/v1/solve/sessions/{sid}", headers=auth(token)).status_code == 404

    w = client.post("/api/v1/solve/wrongs", json={"session_id": sid}, headers=auth(token))
    assert w.status_code == 404


def test_delete_wrong_unlinks_palace_item(client, token, app, seeded):
    """SLV-05：删错题事务内联动解绑宫殿物品（物品保留、link_type=none、link_id=None）；未绑定删除正常。"""
    sid = _seed_session(app, question_text="1+1=?")
    wid = client.post("/api/v1/solve/wrongs", json={"session_id": sid}, headers=auth(token)).get_json()["data"]["wrong"]["id"]

    item = client.post("/api/v1/palace/items", json={"item_type": "frame", "grid_x": 2, "grid_y": 0}, headers=auth(token)).get_json()["data"]
    item_id = item["id"]
    r = client.post(f"/api/v1/palace/items/{item_id}/link", json={"link_type": "wrong", "link_id": wid}, headers=auth(token))
    assert r.status_code == 200

    assert client.delete(f"/api/v1/solve/wrongs/{wid}", headers=auth(token)).status_code == 200

    items = client.get("/api/v1/palace/items", headers=auth(token)).get_json()["data"]["items"]
    linked = next(i for i in items if i["id"] == item_id)
    assert linked["link_type"] == "none"
    assert linked["link_id"] is None

    # 未绑定任何物品的错题删除正常 200
    sid2 = _seed_session(app, question_text="2+2=?")
    wid2 = client.post("/api/v1/solve/wrongs", json={"session_id": sid2}, headers=auth(token)).get_json()["data"]["wrong"]["id"]
    assert client.delete(f"/api/v1/solve/wrongs/{wid2}", headers=auth(token)).status_code == 200


def test_parse_hints_strips_markdown_fence():
    text = '```json\n["请先读题", "选对公式", "注意单位"]\n```'
    assert solve_service._parse_hints(text) == ["请先读题", "选对公式", "注意单位"]


def test_parse_hints_bracket_fallback_with_extra_text():
    text = '以下是三条提示：["请先读题", "选对公式", "注意单位"]，请参考。'
    assert solve_service._parse_hints(text) == ["请先读题", "选对公式", "注意单位"]


def test_ocr_placeholder_not_cached(client, token, app, seeded, monkeypatch):
    monkeypatch.setattr(solve_settings, "ocr_provider", lambda: "real")
    monkeypatch.setattr(ai_client, "vision_extract", lambda *a, **k: solve_service.OCR_PLACEHOLDER)
    raw = b"\x89PNG\r\n\x1a\n" + b"\x00" * 10
    resp = client.post("/api/v1/solve/ocr", data={"file": (io.BytesIO(raw), "q.png")}, content_type="multipart/form-data", headers=auth(token))
    assert resp.status_code == 200
    assert resp.get_json()["data"]["question_text"] == solve_service.OCR_PLACEHOLDER
    with app.app_context():
        assert db.session.query(SolveOcrRecord).count() == 0


def test_ocr_empty_not_cached(client, token, app, seeded, monkeypatch):
    monkeypatch.setattr(solve_settings, "ocr_provider", lambda: "real")
    monkeypatch.setattr(ai_client, "vision_extract", lambda *a, **k: "   ")
    raw = b"\x89PNG\r\n\x1a\n" + b"\x00" * 10
    resp = client.post("/api/v1/solve/ocr", data={"file": (io.BytesIO(raw), "q.png")}, content_type="multipart/form-data", headers=auth(token))
    assert resp.status_code == 200
    assert resp.get_json()["data"]["question_text"] == solve_service.OCR_PLACEHOLDER
    with app.app_context():
        assert db.session.query(SolveOcrRecord).count() == 0


def test_ocr_quota_and_too_large_not_cached(client, token, app, seeded, monkeypatch):
    from app.common.errors import ApiError
    monkeypatch.setattr(solve_settings, "ocr_provider", lambda: "real")
    raw = b"\x89PNG\r\n\x1a\n" + b"\x00" * 10

    def raise_quota(*a, **k):
        raise ApiError("AI_QUOTA_EXCEEDED", "今日识图次数已达上限", 429)
    monkeypatch.setattr(ai_client, "vision_extract", raise_quota)
    assert client.post("/api/v1/solve/ocr", data={"file": (io.BytesIO(raw), "q.png")}, content_type="multipart/form-data", headers=auth(token)).status_code == 200

    def raise_too_large(*a, **k):
        raise ApiError("FILE_TOO_LARGE", "图片超过识图体积上限", 413)
    monkeypatch.setattr(ai_client, "vision_extract", raise_too_large)
    assert client.post("/api/v1/solve/ocr", data={"file": (io.BytesIO(raw), "q.png")}, content_type="multipart/form-data", headers=auth(token)).status_code == 200

    with app.app_context():
        assert db.session.query(SolveOcrRecord).count() == 0


def test_ocr_concurrent_unique_key_falls_back_to_cache(client, token, app, seeded, monkeypatch):
    from types import SimpleNamespace
    from sqlalchemy.exc import IntegrityError
    from app.common import storage as storage_module

    calls = {"vision": 0}
    deleted = []
    def fake_vision(image_bytes, **kwargs):
        calls["vision"] += 1
        return "识别结果"
    monkeypatch.setattr(solve_settings, "ocr_provider", lambda: "real")
    monkeypatch.setattr(ai_client, "vision_extract", fake_vision)
    monkeypatch.setattr(storage_module, "delete_stored_file", lambda url: deleted.append(url))

    get_calls = {"n": 0}
    def fake_get_ocr(user_id, image_hash):
        get_calls["n"] += 1
        if get_calls["n"] == 1:
            return None
        return SimpleNamespace(question_text="胜出方题干", image_url="/uploads/solve/1/winner.png", uncertain_segments=[])

    def fake_create(user_id, fields):
        raise IntegrityError("dup", {}, None)

    monkeypatch.setattr(repository, "get_ocr_record", fake_get_ocr)
    monkeypatch.setattr(repository, "create_ocr_record", fake_create)

    raw = b"\x89PNG\r\n\x1a\n" + b"\x00" * 10
    resp = client.post("/api/v1/solve/ocr", data={"file": (io.BytesIO(raw), "q.png")}, content_type="multipart/form-data", headers=auth(token))
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["question_text"] == "胜出方题干"
    assert calls["vision"] == 1
    assert len(deleted) == 1  # 落败方落盘文件已删除


def test_ocr_other_error_cleans_orphan(client, token, app, seeded, monkeypatch):
    from pathlib import Path
    from app.common import storage as storage_module

    deleted = []
    real_delete = storage_module.delete_stored_file
    def spy_delete(url):
        deleted.append(url)
        return real_delete(url)
    monkeypatch.setattr(storage_module, "delete_stored_file", spy_delete)
    monkeypatch.setattr(solve_settings, "ocr_provider", lambda: "real")
    raw = b"\x89PNG\r\n\x1a\n" + b"\x00" * 10

    def upload_files():
        d = Path(app.config["UPLOAD_DIR"])
        return [p for p in d.rglob("*") if p.is_file()] if d.exists() else []

    # 非 429/413 的 ApiError（AIClientError 502）：清孤儿图 + 原样 502
    def raise_aiclient(*a, **k):
        raise ai_client.AIClientError("识图服务暂时不可用，请重试")
    monkeypatch.setattr(ai_client, "vision_extract", raise_aiclient)
    resp = client.post("/api/v1/solve/ocr", data={"file": (io.BytesIO(raw), "q.png")}, content_type="multipart/form-data", headers=auth(token))
    assert resp.status_code == 502
    assert len(deleted) == 1
    assert upload_files() == []

    # 非 ApiError 异常：直接 service 调用断言原样上抛 + 清孤儿图
    deleted.clear()
    class FakeFile:
        filename = "q.png"
        def read(self, n):
            return raw
    def raise_value(*a, **k):
        raise ValueError("boom")
    monkeypatch.setattr(ai_client, "vision_extract", raise_value)
    with app.app_context():
        with pytest.raises(ValueError):
            solve_service.ocr(1, FakeFile(), {})
    assert len(deleted) == 1
    assert upload_files() == []


def _seed_wrong(app, user_id=1, question_text="求导 f(x)=x^2", subject_tag="数学", knowledge_tags=None):
    with app.app_context():
        w = WrongQuestion(user_id=user_id, question_text=question_text, subject_tag=subject_tag, knowledge_tags=knowledge_tags)
        db.session.add(w)
        db.session.commit()
        return w.id


def test_variants_validation_422(client, token, app, seeded):
    for payload in ({"count": 3}, {"wrong_id": 0}, {"wrong_id": -1}, {"wrong_id": 2 ** 63}):
        assert client.post("/api/v1/solve/variants", json=payload, headers=auth(token)).status_code == 422
    assert client.post("/api/v1/solve/variants", json={"wrong_id": 1, "count": 0}, headers=auth(token)).status_code == 422
    assert client.post("/api/v1/solve/variants", json={"wrong_id": 1, "count": 6}, headers=auth(token)).status_code == 422
    assert client.post("/api/v1/solve/variants", json={"wrong_id": 1, "difficulty": "hard"}, headers=auth(token)).status_code == 422


def test_variants_404_no_llm(client, token, app, seeded, monkeypatch):
    calls = {"n": 0}
    monkeypatch.setattr(ai_client, "complete_chat", lambda *a, **k: calls.__setitem__("n", calls["n"] + 1) or "[]")
    # 不存在
    assert client.post("/api/v1/solve/variants", json={"wrong_id": 999999}, headers=auth(token)).status_code == 404
    # 他人错题（隔离）
    wid = _seed_wrong(app, user_id=2, question_text="别人的题")
    assert client.post("/api/v1/solve/variants", json={"wrong_id": wid}, headers=auth(token)).status_code == 404
    assert calls["n"] == 0  # 归属校验 404 未调 LLM，不扣额度


def test_variants_locked_401(client, token, app, seeded):
    with app.app_context():
        db.session.execute(text("UPDATE user_account SET status='locked' WHERE id=1"))
        db.session.commit()
    assert client.post("/api/v1/solve/variants", json={"wrong_id": 1}, headers=auth(token)).status_code == 401


def test_variants_200_mock(client, token, app, seeded):
    wid = _seed_wrong(app, user_id=1, knowledge_tags=["导数"])
    resp = client.post("/api/v1/solve/variants", json={"wrong_id": wid}, headers=auth(token))
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["wrong_id"] == wid
    assert data["subject_tag"] == "数学"
    assert data["knowledge_tags"] == ["导数"]
    assert isinstance(data["items"], list) and len(data["items"]) >= 1
    it = data["items"][0]
    assert set(it.keys()) == {"question_text", "answer", "solution_steps", "knowledge_tags", "difficulty"}
    assert it["question_text"] and it["answer"]
    assert isinstance(it["solution_steps"], list)
    assert isinstance(it["knowledge_tags"], list)
    assert it["difficulty"] in ("same", "easier", "harder")


def test_variants_parse_fallback_and_difficulty(client, token, app, seeded, monkeypatch):
    wid = _seed_wrong(app, user_id=1, question_text="1+1=?")
    # 带 ```json 围栏 + 末尾夹带文字 + 某项 difficulty 非法 → 回落为入参
    payload = (
        '```json\n[{"question_text":"变式1","answer":"2","solution_steps":["算"],'
        '"knowledge_tags":["加法"],"difficulty":"hard"}]\n```\n供参考。'
    )
    monkeypatch.setattr(ai_client, "complete_chat", lambda *a, **k: payload)
    resp = client.post("/api/v1/solve/variants", json={"wrong_id": wid, "difficulty": "easier"}, headers=auth(token))
    assert resp.status_code == 200
    it = resp.get_json()["data"]["items"][0]
    assert it["question_text"] == "变式1"
    assert it["difficulty"] == "easier"  # "hard" 非法 → 回落为入参 difficulty


def test_variants_uncategorized_subject_tag(client, token, app, seeded):
    wid = _seed_wrong(app, user_id=1, subject_tag="未分类")
    resp = client.post("/api/v1/solve/variants", json={"wrong_id": wid}, headers=auth(token))
    assert resp.status_code == 200
    assert resp.get_json()["data"]["subject_tag"] == "未分类"


def test_variants_clean_steps_and_tags(client, token, app, seeded, monkeypatch):
    wid = _seed_wrong(app, user_id=1, question_text="1+1=?")
    payload = json.dumps([{
        "question_text": "变式1",
        "answer": "2",
        "solution_steps": ["  ", "第一步 ", "", 2, None],
        "knowledge_tags": ["", " 标签 ", None],
        "difficulty": "same",
    }], ensure_ascii=False)
    monkeypatch.setattr(ai_client, "complete_chat", lambda *a, **k: payload)
    resp = client.post("/api/v1/solve/variants", json={"wrong_id": wid}, headers=auth(token))
    assert resp.status_code == 200
    it = resp.get_json()["data"]["items"][0]
    assert it["solution_steps"] == ["第一步"]
    assert it["knowledge_tags"] == ["标签"]


def test_variants_fence_with_stray_brackets(client, token, app, seeded, monkeypatch):
    wid = _seed_wrong(app, user_id=1, question_text="1+1=?")
    payload = (
        '[same]\n```json\n[{"question_text":"变式1","answer":"2","solution_steps":["算"],'
        '"knowledge_tags":["加法"],"difficulty":"same"}]\n```\n[注：仅供参考]'
    )
    monkeypatch.setattr(ai_client, "complete_chat", lambda *a, **k: payload)
    resp = client.post("/api/v1/solve/variants", json={"wrong_id": wid}, headers=auth(token))
    assert resp.status_code == 200
    it = resp.get_json()["data"]["items"][0]
    assert it["question_text"] == "变式1"
    assert it["answer"] == "2"
    assert it["difficulty"] == "same"


def test_variants_parse_fail_502(client, token, app, seeded, monkeypatch):
    wid = _seed_wrong(app, user_id=1, question_text="1+1=?")
    for bad in ("这不是 JSON", "[]", '[{"foo": "bar"}]'):
        monkeypatch.setattr(ai_client, "complete_chat", lambda *a, bad=bad, **k: bad)
        resp = client.post("/api/v1/solve/variants", json={"wrong_id": wid}, headers=auth(token))
        assert resp.status_code == 502


def test_variants_no_persist(client, token, app, seeded):
    wid = _seed_wrong(app, user_id=1, question_text="1+1=?")
    with app.app_context():
        before_sessions = db.session.query(func.count()).select_from(SolveSession).scalar()
        before_wrongs = db.session.query(func.count()).select_from(WrongQuestion).scalar()
    assert client.post("/api/v1/solve/variants", json={"wrong_id": wid}, headers=auth(token)).status_code == 200
    with app.app_context():
        after_sessions = db.session.query(func.count()).select_from(SolveSession).scalar()
        after_wrongs = db.session.query(func.count()).select_from(WrongQuestion).scalar()
    assert before_sessions == after_sessions
    assert before_wrongs == after_wrongs


def test_solve_export_user_data(client, token, app, seeded):
    sid = _seed_session(app, user_id=1, question_text="1+1=?")
    with app.app_context():
        w = WrongQuestion(user_id=1, question_text="错题", question_hash="eh1")
        db.session.add(w)
        db.session.commit()
        wid = w.id
        r = SolveOcrRecord(user_id=1, image_hash="h1", image_url="/uploads/solve/1/a.png", question_text="题干")
        db.session.add(r)
        db.session.commit()
        ocr_id = r.id
        draft = SolveSession(user_id=1, subject_tag="数学", source="manual", question_text="草稿", status="hinting", hints=["a", "b", "c"])
        db.session.add(draft)
        db.session.commit()

    with app.app_context():
        data = solve_service.export_user_data(1)
        assert set(data.keys()) == {"sessions", "wrongs", "ocr_records", "truncated"}
        assert data["truncated"] is False
        assert [s["id"] for s in data["sessions"]] == [sid]  # 仅 solved，不含 hinting 草稿
        assert len(data["wrongs"]) == 1 and data["wrongs"][0]["id"] == wid
        assert len(data["ocr_records"]) == 1 and data["ocr_records"][0]["id"] == ocr_id
        assert "草稿" not in json.dumps(data["sessions"], ensure_ascii=False)

        data2 = solve_service.export_user_data(2)
        assert data2["sessions"] == [] and data2["wrongs"] == [] and data2["ocr_records"] == []
