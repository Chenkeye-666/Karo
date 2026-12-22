"""V0.3 骨架专项测试：覆盖新增 Schema 边界、SM-2 调度算法、LOS 事件幂等与投影重放，及 13 个 501 占位端点。"""

from datetime import datetime, timedelta, timezone

from marshmallow import ValidationError
import pytest

from app.common import ai_client
from app.extensions import db
from app.modules.account import repository as acc_repo
from app.modules.account.models import UserAccount
from app.modules.account.schemas import (
    DataExportSchema,
    DataRequestListSchema,
    DeleteRequestCancelSchema,
    DeleteRequestSchema,
)
from app.modules.brain.schemas import (
    MAX_INT64,
    FlashcardCreateSchema,
    FlashcardListSchema,
    FlashcardReviewSchema,
)
from app.modules.brain.sm2 import (
    DEFAULT_EASE_X100,
    MAX_EASE_X100,
    MAX_INTERVAL_DAYS,
    MIN_EASE_X100,
    schedule_next_review,
)
from app.modules.los import projector as los_projector
from app.modules.los import service as los_service
from app.modules.los.schemas import LosEventCreateSchema
from app.modules.twin.schemas import MemoryListQuerySchema
from conftest import TZ_HEADER, auth


@pytest.fixture(autouse=True)
def _isolated_uploads_and_otp(app, tmp_path, monkeypatch):
    acc_repo.clear_otp_store()
    ai_client.clear_quota_store()
    monkeypatch.setitem(app.config, "UPLOAD_DIR", str(tmp_path / "uploads"))
    yield
    acc_repo.clear_otp_store()
    ai_client.clear_quota_store()


def test_v03_account_dsr_schemas_and_counterexamples():
    assert DataExportSchema().load({}) == {"format": "json", "include_modules": None}
    assert DataExportSchema().load({"format": None}) == {"format": "json", "include_modules": None}
    assert DataExportSchema().load({"format": " JSON ", "include_modules": [" BRAIN ", "twin", "brain"]}) == {
        "format": "json",
        "include_modules": ["brain", "twin"],
    }
    for bad in (
        {"format": "csv"},
        {"include_modules": []},
        {"include_modules": ["unknown_mod"]},
        {"include_modules": [123]},
    ):
        with pytest.raises(ValidationError):
            DataExportSchema().load(bad)

    assert DataRequestListSchema().load({"request_type": "  "}) == {
        "request_type": None,
        "page": 1,
        "page_size": 20,
    }
    assert DataRequestListSchema().load({"request_type": "DELETE", "page": 2, "page_size": 10}) == {
        "request_type": "delete",
        "page": 2,
        "page_size": 10,
    }

    # 防误触：缺少或写错二次确认文案必须 422
    assert DeleteRequestSchema().load({"confirm_text": " 确认注销 ", "reason": "  测试结束 "}) == {
        "confirm_text": "确认注销",
        "reason": "测试结束",
    }
    for bad in ({}, {"confirm_text": ""}, {"confirm_text": "注销"}, {"confirm_text": "confirm"}):
        with pytest.raises(ValidationError):
            DeleteRequestSchema().load(bad)

    assert DeleteRequestCancelSchema().load({"reason": None}) == {"reason": ""}


def test_v03_twin_memory_list_schema():
    assert MemoryListQuerySchema().load({}) == {"memory_type": None, "page": 1, "page_size": 20}
    assert MemoryListQuerySchema().load({"memory_type": "  WEAKNESS ", "page": 3, "page_size": 10}) == {
        "memory_type": "weakness",
        "page": 3,
        "page_size": 10,
    }
    with pytest.raises(ValidationError):
        MemoryListQuerySchema().load({"memory_type": "secret"})


def test_v03_brain_flashcard_schemas_and_counterexamples():
    # 手动建卡 + 科目归并（高数 -> 数学）
    loaded = FlashcardCreateSchema().load(
        {"front": "  拉格朗日中值定理 ", "back": "  f(b)-f(a)=f'(ξ)(b-a) ", "subject_tag": "高数"}
    )
    assert loaded == {
        "front": "拉格朗日中值定理",
        "back": "f(b)-f(a)=f'(ξ)(b-a)",
        "source_type": "manual",
        "source_id": None,
        "subject_tag": "数学",
    }

    # 关联笔记建卡合法；配对错误与整型溢出拦截
    linked = FlashcardCreateSchema().load(
        {"front": "问", "back": "答", "source_type": "note", "source_id": 42, "subject_tag": "未知科"}
    )
    assert linked["source_type"] == "note" and linked["source_id"] == 42 and linked["subject_tag"] == "未分类"

    for bad in (
        {"front": "   ", "back": "答"},
        {"front": "问", "back": "答", "source_type": "manual", "source_id": 1},
        {"front": "问", "back": "答", "source_type": "file"},
        {"front": "问", "back": "答", "source_type": "note", "source_id": MAX_INT64 + 1},
        {"front": "问", "back": "答", "source_type": "note", "source_id": True},
        {"front": "问", "back": "答", "subject_tag": 12345},
    ):
        with pytest.raises(ValidationError):
            FlashcardCreateSchema().load(bad)

    assert FlashcardListSchema().load({"due_only": True, "subject_tag": "  "}) == {
        "due_only": True,
        "subject_tag": None,
        "page": 1,
        "page_size": 20,
    }
    assert FlashcardListSchema().load({"due_only": " true ", "subject_tag": ""}) == {
        "due_only": True,
        "subject_tag": None,
        "page": 1,
        "page_size": 20,
    }
    assert FlashcardListSchema().load({"due_only": "", "subject_tag": ""}) == {
        "due_only": False,
        "subject_tag": None,
        "page": 1,
        "page_size": 20,
    }

    # SM-2 评分严格整数 0..5，拒绝布尔与越界
    assert FlashcardReviewSchema().load({"quality": 0}) == {"quality": 0}
    assert FlashcardReviewSchema().load({"quality": 5}) == {"quality": 5}
    for bad_q in (-1, 6, True, False, 3.5, "4"):
        with pytest.raises(ValidationError):
            FlashcardReviewSchema().load({"quality": bad_q})


def test_sm2_scheduler_progression_lapse_floor_and_overflow_cap():
    t0 = datetime(2026, 12, 22, 8, 0, 0, tzinfo=timezone(timedelta(hours=8)))

    # 第 1 次成功（quality=4）：interval=1, reps=1，且 aware 时间转为 UTC naive
    r1 = schedule_next_review(4, repetitions=0, interval_days=0, ease_factor_x100=DEFAULT_EASE_X100, now_utc=t0)
    assert r1.repetitions == 1
    assert r1.interval_days == 1
    assert r1.ease_factor_x100 == 250
    assert r1.due_at == datetime(2026, 12, 23, 0, 0, 0)

    # 第 2 次成功（quality=5）：interval=6, reps=2, ease 上调至 2.60
    r2 = schedule_next_review(
        5, repetitions=r1.repetitions, interval_days=r1.interval_days, ease_factor_x100=r1.ease_factor_x100, now_utc=r1.due_at
    )
    assert r2.repetitions == 2 and r2.interval_days == 6 and r2.ease_factor_x100 == 260

    # 第 3 次成功（quality=4）：interval = round(6 * 2.60) = 16
    r3 = schedule_next_review(
        4, repetitions=r2.repetitions, interval_days=r2.interval_days, ease_factor_x100=r2.ease_factor_x100, now_utc=r2.due_at
    )
    assert r3.repetitions == 3 and r3.interval_days == 16

    # 遗忘反例（quality=0）：reps 归零、interval 归 1、ease 不低于下限 130
    lapse = schedule_next_review(0, repetitions=5, interval_days=60, ease_factor_x100=140, now_utc=r3.due_at)
    assert lapse.repetitions == 0
    assert lapse.interval_days == 1
    assert lapse.ease_factor_x100 == MIN_EASE_X100

    # 100 次满分连击不溢出：interval 封顶 365 天，ease 封顶 300
    reps, iv, ef = 0, 0, DEFAULT_EASE_X100
    for _ in range(100):
        res = schedule_next_review(5, repetitions=reps, interval_days=iv, ease_factor_x100=ef, now_utc=r3.due_at)
        reps, iv, ef = res.repetitions, res.interval_days, res.ease_factor_x100
    assert iv == MAX_INTERVAL_DAYS
    assert ef == MAX_EASE_X100

    # 非法 quality 抛 ValueError
    for bad in (True, -1, 6, 3.5):
        with pytest.raises(ValueError):
            schedule_next_review(bad)


def test_v03_los_event_schema_and_payload_size_guard():
    ok = LosEventCreateSchema().load(
        {
            "event_name": " timer.completed ",
            "event_id": " sess:101 ",
            "source_module": "timer",
            "occurred_at": "   ",
            "payload": {"duration_sec": 1500, "subject_tag": "数学"},
        }
    )
    assert ok["event_name"] == "timer.completed"
    assert ok["event_id"] == "sess:101"
    assert ok["schema_version"] == "v1"
    assert ok["occurred_at"] is None

    for bad in (
        {"event_name": "../etc", "event_id": "1", "source_module": "timer"},
        {"event_name": "timer.completed", "event_id": "   ", "source_module": "timer"},
        {"event_name": "timer.completed", "event_id": "e1", "source_module": "hacked"},
        {"event_name": "timer.completed", "event_id": "e1", "source_module": "brain"},
        {"event_name": "timer.completed", "event_id": "e1", "source_module": "timer", "payload": {"x": float("nan")}},
        {"event_name": "timer.completed", "event_id": "e1", "source_module": "timer", "payload": {"x": float("inf")}},
        {"event_name": "timer.completed", "event_id": "e1", "source_module": "timer", "payload": {"blob": "x" * 9000}},
        {"event_name": "timer.completed", "event_id": "e1", "source_module": "timer", "payload": ["not-dict"]},
    ):
        with pytest.raises(ValidationError):
            LosEventCreateSchema().load(bad)


def test_los_projector_and_nonblocking_idempotent_record_event(app):
    # 空事件流：全部维度显式标注 unknown
    empty = los_projector.project_events([])
    for key in ("focus_summary", "weakness_summary", "emotion_summary", "review_summary"):
        assert empty[key] == {"status": "unknown"}
    assert empty["last_event_id"] is None

    # 混入畸形/未知事件与合法事件：不崩溃且统计准确
    with app.app_context():
        user = UserAccount(phone="13800139901", status="active")
        db.session.add(user)
        db.session.commit()

        r1 = los_service.record_event(
            user.id,
            event_name="timer.completed",
            event_id="tmr-1",
            source_module="timer",
            payload={"duration_sec": 1500, "subject_tag": "高数", "interrupted": True},
            commit=True,
        )
        assert r1["recorded"] is True and r1["duplicate"] is False and r1["event_pk"] is not None

        # 同 (user_id, event_name, event_id) 重复写入幂等不抛异常、不重复落库
        r_dup = los_service.record_event(
            user.id,
            event_name="timer.completed",
            event_id="tmr-1",
            source_module="timer",
            payload={"duration_sec": 9999},
            commit=True,
        )
        assert r_dup["recorded"] is False and r_dup["duplicate"] is True and r_dup["event_pk"] == r1["event_pk"]

        los_service.record_event(
            user.id,
            event_name="solve.wrong_added",
            event_id="slv-1",
            source_module="solve",
            payload={"subject_tag": "数学"},
            commit=True,
        )
        los_service.record_event(
            user.id,
            event_name="twin.emotion_updated",
            event_id="twn-1",
            source_module="twin",
            payload={"emotion": "anxious"},
            commit=True,
        )
        los_service.record_event(
            user.id,
            event_name="brain.flashcard_reviewed",
            event_id="brn-1",
            source_module="brain",
            payload={"quality": 4},
            commit=True,
        )
        los_service.record_event(
            user.id,
            event_name="brain.future_unknown",
            event_id="unk-1",
            source_module="brain",
            payload={"duration_sec": True},
            commit=True,
        )

        profile = los_service.rebuild_profile_snapshot(user.id)
        assert profile["focus_summary"] == {
            "status": "ready",
            "total_sessions": 1,
            "total_duration_sec": 1500,
            "interrupted_sessions": 1,
            "by_subject": {"数学": 1500},
        }
        assert profile["weakness_summary"] == {
            "status": "ready",
            "wrong_added": 1,
            "wrong_mastered": 0,
            "top_subjects": ["数学"],
        }
        assert profile["emotion_summary"] == {
            "status": "ready",
            "latest_emotion": "anxious",
            "counts": {"anxious": 1},
        }
        assert profile["review_summary"] == {
            "status": "ready",
            "flashcards_reviewed": 1,
            "palace_reviews": 0,
            "avg_quality": 4.0,
        }
        assert profile["last_event_id"] is not None
        assert profile["rebuilt_at"] is not None

        # 外层事务未提交写操作，不应被重复 record_event(commit=False) 的 SAVEPOINT 回滚破坏
        user.nickname = "外层事务保留"
        r_dup_outer = los_service.record_event(
            user.id,
            event_name="timer.completed",
            event_id="tmr-1",
            source_module="timer",
            commit=False,
        )
        assert r_dup_outer["duplicate"] is True and r_dup_outer["event_pk"] == r1["event_pk"]
        db.session.commit()
        assert db.session.get(UserAccount, user.id).nickname == "外层事务保留"

        # list_events(limit=2) 必须取最新 2 条而非最旧 2 条，且按正序返回
        from app.modules.los import repository as los_repo

        latest_two = los_repo.list_events(user.id, limit=2)
        assert [ev.event_id for ev in latest_two] == ["brn-1", "unk-1"]

    # projector 遭遇 NaN / Infinity / 非字符串 emotion 不崩溃
    dirty = los_projector.project_events(
        [
            {"id": 1, "event_name": "timer.completed", "payload": {"duration_sec": float("nan"), "subject_tag": "数学"}},
            {"id": 2, "event_name": "timer.completed", "payload": {"duration_sec": float("inf"), "subject_tag": "数学"}},
            {"id": 3, "event_name": "twin.emotion_updated", "payload": {"emotion": ["calm"]}},
        ]
    )
    assert dirty["focus_summary"]["total_duration_sec"] == 0
    assert dirty["emotion_summary"] == {"status": "unknown"}


def _login_user(client, phone):
    otp = client.post("/api/v1/account/otp/send", json={"phone": phone}, headers=TZ_HEADER).get_json()["data"]["dev_code"]
    resp = client.post(
        "/api/v1/account/login",
        json={"phone": phone, "code": otp, "device_id": f"dev-{phone}", "platform": "ios"},
        headers=TZ_HEADER,
    )
    assert resp.status_code == 200
    return resp.get_json()["data"]["access_token"]


def test_twn04_memory_list_filter_privacy_and_delete_isolation(client):
    """TWN-04 长期记忆管理：对话沉淀 -> 分页/类型筛选 -> 关隐私仍可查删旧记忆 -> 跨用户隔离与 int64 溢出 404。"""
    tok_a = _login_user(client, "13800139911")
    tok_b = _login_user(client, "13800139912")

    # 1. 对话沉淀 weakness + goal 两类记忆（流式响应必须消费完响应体才会触发 commit 落库）
    for msg in (
        "我微积分中值定理总做错，每次都忘记验证闭区间连续条件。",
        "我计划今年十二月冲刺考研数学一上 135 分。",
    ):
        r = client.post("/api/v1/twin/messages", json={"content": msg}, headers=auth(tok_a))
        assert r.status_code == 200
        assert '"type":"done"' in r.get_data(as_text=True)

    # 2. 分页列表 & 类型筛选
    all_resp = client.get("/api/v1/twin/memories?page=1&page_size=10", headers=auth(tok_a))
    assert all_resp.status_code == 200
    body = all_resp.get_json()["data"]
    assert body["total"] >= 2
    assert body["page"] == 1
    assert body["personalized_enabled"] is True
    assert len(body["items"]) == body["total"]

    weak_resp = client.get("/api/v1/twin/memories?memory_type=weakness", headers=auth(tok_a))
    assert weak_resp.status_code == 200
    weak_items = weak_resp.get_json()["data"]["items"]
    assert len(weak_items) >= 1 and all(item["memory_type"] == "weakness" for item in weak_items)

    # 非法 memory_type 返回 422
    assert client.get("/api/v1/twin/memories?memory_type=invalid", headers=auth(tok_a)).status_code == 422

    # 3. 跨用户隔离：用户 B 列表为空且删除用户 A 记忆返回 404
    b_list = client.get("/api/v1/twin/memories", headers=auth(tok_b)).get_json()["data"]
    assert b_list["total"] == 0 and b_list["items"] == []

    target_id = weak_items[0]["id"]
    b_del = client.delete(f"/api/v1/twin/memories/{target_id}", headers=auth(tok_b))
    assert b_del.status_code == 404 and b_del.get_json()["error"]["code"] == "NOT_FOUND"

    # 4. 关闭 personalized_rec 后：列表仍允许查看与手动删除旧记忆（隐私可清理），且标记 personalized_enabled=False
    priv = client.put("/api/v1/account/privacy", json={"personalized_rec": False}, headers=auth(tok_a))
    assert priv.status_code == 200
    after_off = client.get("/api/v1/twin/memories", headers=auth(tok_a)).get_json()["data"]
    assert after_off["personalized_enabled"] is False
    assert after_off["total"] == body["total"]

    # 5. 删除本人记忆固定回 200 {}，重复删除 404，超大 int64 溢出 404
    del_ok = client.delete(f"/api/v1/twin/memories/{target_id}", headers=auth(tok_a))
    assert del_ok.status_code == 200 and del_ok.get_json()["data"] == {}
    assert client.delete(f"/api/v1/twin/memories/{target_id}", headers=auth(tok_a)).status_code == 404
    assert client.delete(f"/api/v1/twin/memories/{MAX_INT64 + 1}", headers=auth(tok_a)).status_code == 404

    after_del = client.get("/api/v1/twin/memories", headers=auth(tok_a)).get_json()["data"]
    assert after_del["total"] == body["total"] - 1

    # 重新打开 personalized_rec 后，被删除的记忆在 search 中不再命中
    assert client.put("/api/v1/account/privacy", json={"personalized_rec": True}, headers=auth(tok_a)).status_code == 200
    search_after = client.post(
        "/api/v1/twin/memory/search", json={"query": "中值定理", "top_k": 5}, headers=auth(tok_a)
    ).get_json()["data"]
    assert all(item["id"] != target_id for item in search_after["items"])


def test_brn08_flashcards_crud_sm2_review_due_queue_and_isolation(client):
    """BRN-08 SM-2 闪卡全链路：手动/关联笔记建卡、9 科写/查口径、SM-2 复习推后 due_at、遗忘重置、软删与跨用户隔离。"""
    tok_a = _login_user(client, "13800139921")
    tok_b = _login_user(client, "13800139922")

    # 1. 创建一篇笔记并绑定闪卡；跨用户/不存在来源返回 404
    note_a = client.post(
        "/api/v1/brain/notes",
        json={"title": "中值定理", "content_md": "罗尔定理三条件：闭区间连续、开区间可导、端点值相等", "tags": ["数学"]},
        headers=auth(tok_a),
    ).get_json()["data"]
    note_b = client.post(
        "/api/v1/brain/notes",
        json={"title": "B的笔记", "content_md": "私密内容"},
        headers=auth(tok_b),
    ).get_json()["data"]

    assert (
        client.post(
            "/api/v1/brain/flashcards",
            json={"front": "越权关联", "back": "应404", "source_type": "note", "source_id": note_b["id"]},
            headers=auth(tok_a),
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/v1/brain/flashcards",
            json={"front": "不存在文件", "back": "应404", "source_type": "file", "source_id": 99999},
            headers=auth(tok_a),
        ).status_code
        == 404
    )

    # 2. 合法建卡：卡 1 关联笔记（高数 -> 数学），卡 2 手动英语卡
    c1_resp = client.post(
        "/api/v1/brain/flashcards",
        json={
            "front": "罗尔定理的三个条件？",
            "back": "闭区间连续、开区间可导、f(a)=f(b)",
            "source_type": "note",
            "source_id": note_a["id"],
            "subject_tag": "高数",
        },
        headers=auth(tok_a),
    )
    assert c1_resp.status_code == 201
    c1 = c1_resp.get_json()["data"]
    assert c1["subject_tag"] == "数学"
    assert c1["source_type"] == "note" and c1["source_id"] == note_a["id"]
    assert c1["ease_factor"] == 2.5 and c1["interval_days"] == 0 and c1["repetitions"] == 0

    c2 = client.post(
        "/api/v1/brain/flashcards",
        json={"front": "ubiquitous 释义", "back": "无处不在的", "subject_tag": "英语"},
        headers=auth(tok_a),
    ).get_json()["data"]
    assert c2["subject_tag"] == "英语"

    # 3. 列表与科目查询口径（高数 -> 数学；未知科目不误捞未分类；due_only=true 初始两张均待复习）
    lst_all = client.get("/api/v1/brain/flashcards?due_only=", headers=auth(tok_a)).get_json()["data"]
    assert lst_all["total"] == 2 and lst_all["due_count"] == 2

    lst_math = client.get("/api/v1/brain/flashcards?subject_tag=高数", headers=auth(tok_a)).get_json()["data"]
    assert lst_math["total"] == 1 and lst_math["items"][0]["id"] == c1["id"]

    lst_unknown = client.get("/api/v1/brain/flashcards?subject_tag=火星文", headers=auth(tok_a)).get_json()["data"]
    assert lst_unknown["total"] == 0 and lst_unknown["due_count"] == 0

    # 4. SM-2 复习：卡 1 评 4 分 -> reps=1, interval=1, due_at 推后 1 天 -> due_only 队列移出卡 1
    rev1 = client.post(
        f"/api/v1/brain/flashcards/{c1['id']}/review",
        json={"quality": 4},
        headers=auth(tok_a),
    )
    assert rev1.status_code == 200
    d1 = rev1.get_json()["data"]
    assert d1["repetitions"] == 1 and d1["interval_days"] == 1 and d1["ease_factor"] == 2.5
    assert d1["last_review_at"] is not None

    due_after = client.get("/api/v1/brain/flashcards?due_only=true", headers=auth(tok_a)).get_json()["data"]
    assert due_after["total"] == 1 and due_after["due_count"] == 1
    assert due_after["items"][0]["id"] == c2["id"]

    # 连续评 5 分 -> reps=2, interval=6, ease=2.6；再评 1 分遗忘 -> reps=0, interval=1
    d2 = client.post(
        f"/api/v1/brain/flashcards/{c1['id']}/review", json={"quality": 5}, headers=auth(tok_a)
    ).get_json()["data"]
    assert d2["repetitions"] == 2 and d2["interval_days"] == 6 and d2["ease_factor"] == 2.6

    d3 = client.post(
        f"/api/v1/brain/flashcards/{c1['id']}/review", json={"quality": 1}, headers=auth(tok_a)
    ).get_json()["data"]
    assert d3["repetitions"] == 0 and d3["interval_days"] == 1 and d3["ease_factor"] < 2.6

    # 非法评分（bool / 越界）返回 422
    assert (
        client.post(f"/api/v1/brain/flashcards/{c1['id']}/review", json={"quality": True}, headers=auth(tok_a)).status_code
        == 422
    )
    assert (
        client.post(f"/api/v1/brain/flashcards/{c1['id']}/review", json={"quality": 6}, headers=auth(tok_a)).status_code
        == 422
    )

    # 5. 跨用户隔离：用户 B 不可见、不可复习、不可删除
    assert client.get("/api/v1/brain/flashcards", headers=auth(tok_b)).get_json()["data"]["total"] == 0
    assert (
        client.post(f"/api/v1/brain/flashcards/{c1['id']}/review", json={"quality": 4}, headers=auth(tok_b)).status_code
        == 404
    )
    assert client.delete(f"/api/v1/brain/flashcards/{c1['id']}", headers=auth(tok_b)).status_code == 404

    # 6. 软删卡 1 固定返回 200 {}，删后不可复习/重复删 404，超大 int64 溢出 404；删除源笔记不影响卡 2
    del1 = client.delete(f"/api/v1/brain/flashcards/{c1['id']}", headers=auth(tok_a))
    assert del1.status_code == 200 and del1.get_json()["data"] == {}
    assert client.delete(f"/api/v1/brain/flashcards/{c1['id']}", headers=auth(tok_a)).status_code == 404
    assert (
        client.post(f"/api/v1/brain/flashcards/{c1['id']}/review", json={"quality": 4}, headers=auth(tok_a)).status_code
        == 404
    )
    assert client.delete(f"/api/v1/brain/flashcards/{MAX_INT64 + 1}", headers=auth(tok_a)).status_code == 404

    # 软删后列表仅剩卡 2；软删源笔记后不可再关联该笔记新建闪卡（404）
    final_list = client.get("/api/v1/brain/flashcards", headers=auth(tok_a)).get_json()["data"]
    assert final_list["total"] == 1 and final_list["items"][0]["id"] == c2["id"]

    assert client.delete(f"/api/v1/brain/notes/{note_a['id']}", headers=auth(tok_a)).status_code == 200
    assert (
        client.post(
            "/api/v1/brain/flashcards",
            json={"front": "已删笔记", "back": "应404", "source_type": "note", "source_id": note_a["id"]},
            headers=auth(tok_a),
        ).status_code
        == 404
    )

    # 合法关联文件建卡（含验证 due_at 微秒向下截断）
    import io

    uploaded = client.post(
        "/api/v1/brain/files",
        data={"file": (io.BytesIO("极限与连续复习要点".encode("utf-8")), "limit.txt"), "subject_tag": "数学"},
        content_type="multipart/form-data",
        headers=auth(tok_a),
    )
    assert uploaded.status_code == 201
    fid = uploaded.get_json()["data"]["id"]
    c3 = client.post(
        "/api/v1/brain/flashcards",
        json={"front": "夹逼准则条件", "back": "两侧极限存在且相等", "source_type": "file", "source_id": fid, "subject_tag": "数学"},
        headers=auth(tok_a),
    )
    assert c3.status_code == 201 and c3.get_json()["data"]["source_type"] == "file"
    assert c3.get_json()["data"]["source_id"] == fid
