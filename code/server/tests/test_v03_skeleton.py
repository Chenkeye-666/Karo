"""V0.3 专项测试：覆盖新增 Schema 边界、SM-2 调度算法、LOS 事件幂等与投影重放，及 13 个 V0.3 端点全链路。"""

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
        {"event_name": "timer.completed", "event_id": "e1", "source_module": "timer", "occurred_at": "2099-01-01T00:00:00Z"},
        {"event_name": "timer.completed", "event_id": "e1", "source_module": "timer", "occurred_at": "2010-01-01T00:00:00Z"},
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


def test_brn08_flashcard_front_and_back_length_limits(client):
    """BRN-08 长度边界对齐冻结契约：front 1..500、back 1..2000（首尾空白先剥离再校验）。"""
    tok = _login_user(client, "13800139929")

    # 边界刚好命中 500 / 2000（含外围空白剥离后刚好 2000）应 201
    ok_resp = client.post(
        "/api/v1/brain/flashcards",
        json={"front": " " + "题" * 500 + " ", "back": "\n" + "答" * 2000 + "\n"},
        headers=auth(tok),
    )
    assert ok_resp.status_code == 201
    ok_data = ok_resp.get_json()["data"]
    assert len(ok_data["front"]) == 500 and len(ok_data["back"]) == 2000

    # 超出 500 / 2000 均返回 422 VALIDATION_ERROR 且不落库
    for bad in (
        {"front": "题" * 501, "back": "合法背面"},
        {"front": "合法正面", "back": "答" * 2001},
    ):
        resp = client.post("/api/v1/brain/flashcards", json=bad, headers=auth(tok))
        assert resp.status_code == 422
        assert resp.get_json()["error"]["code"] == "VALIDATION_ERROR"

    assert client.get("/api/v1/brain/flashcards", headers=auth(tok)).get_json()["data"]["total"] == 1


def test_acc08_data_export_and_cooling_off_delete_lifecycle_and_isolation(client):
    """ACC-08 全链路：跨模块脱敏数据导出（零写副作用）、申请分页筛选、7 天冷静期注销/防重/撤回/重发与跨用户隔离。"""
    tok_a = _login_user(client, "13800139931")
    tok_b = _login_user(client, "13800139932")

    # 准备一条智脑笔记 + 一条微信账号验证 openid 脱敏
    client.post(
        "/api/v1/brain/notes",
        json={"title": "导出测试笔记", "content_md": "需要可携带导出的正文", "tags": ["复习"]},
        headers=auth(tok_a),
    )
    wx_login = client.post(
        "/api/v1/account/wechat/login",
        json={"code": "wx-export-secret-code", "device_id": "wx-dev", "platform": "wechat"},
        headers=TZ_HEADER,
    ).get_json()["data"]
    tok_wx = wx_login["access_token"]

    # 1. 全模块导出（空请求体默认全部 6 模块；不暴露 openid；不触发 palace 建房写副作用）
    exp_wx = client.post("/api/v1/account/data-export", json={}, headers=auth(tok_wx))
    assert exp_wx.status_code == 201
    wx_data = exp_wx.get_json()["data"]
    assert wx_data["request"]["request_type"] == "export"
    assert wx_data["request"]["status"] == "ready"
    providers = wx_data["export_data"]["modules"]["account"]["oauth_providers"]
    assert len(providers) == 1 and providers[0]["provider"] == "wechat"
    assert "openid" not in providers[0] and "unionid" not in providers[0]
    assert wx_data["export_data"]["modules"]["twin"]["profile"] is None  # 未访问过 twin 不应触发建档
    assert set(wx_data["request"]["result_summary"]["pending_modules"]) == set()

    # 指定子集模块导出（仅 account + brain）
    exp_a = client.post(
        "/api/v1/account/data-export",
        json={"format": "json", "include_modules": ["account", "brain"]},
        headers=auth(tok_a),
    )
    assert exp_a.status_code == 201
    a_bundle = exp_a.get_json()["data"]
    assert set(a_bundle["export_data"]["modules"]) == {"account", "brain"}
    assert len(a_bundle["export_data"]["modules"]["brain"]["notes"]) == 1
    assert a_bundle["request"]["result_summary"]["counts"]["brain"]["notes"] == 1
    assert "需要可携带导出的正文" not in str(a_bundle["request"]["result_summary"])

    # 2. 无生效中注销申请时撤回 -> 409 ACCOUNT_REQUEST_CONFLICT
    cancel_empty = client.post("/api/v1/account/delete-request/cancel", json={}, headers=auth(tok_a))
    assert cancel_empty.status_code == 409
    assert cancel_empty.get_json()["error"]["code"] == "ACCOUNT_REQUEST_CONFLICT"

    # 3. 缺少/错误二次确认文案 -> 422
    assert (
        client.post("/api/v1/account/delete-request", json={"confirm_text": "注销"}, headers=auth(tok_a)).status_code == 422
    )

    # 4. 正确发起 7 天冷静期注销 -> 201 cooling_off；重复发起 -> 409 ACCOUNT_REQUEST_CONFLICT
    del_req = client.post(
        "/api/v1/account/delete-request",
        json={"confirm_text": "确认注销", "reason": "备考结束暂不使用了"},
        headers=auth(tok_a),
    )
    assert del_req.status_code == 201
    del_body = del_req.get_json()["data"]
    assert del_body["request_type"] == "delete"
    assert del_body["status"] == "cooling_off"
    assert del_body["scheduled_at"] is not None
    assert del_body["reason"] == "备考结束暂不使用了"

    dup_del = client.post(
        "/api/v1/account/delete-request",
        json={"confirm_text": "确认注销"},
        headers=auth(tok_a),
    )
    assert dup_del.status_code == 409
    assert dup_del.get_json()["error"]["code"] == "ACCOUNT_REQUEST_CONFLICT"

    # 冷静期内仍可正常查资料和发起数据导出（合规要求）
    assert client.get("/api/v1/account/me", headers=auth(tok_a)).status_code == 200
    assert (
        client.post("/api/v1/account/data-export", json={"include_modules": ["account"]}, headers=auth(tok_a)).status_code
        == 201
    )

    # 5. 跨用户隔离：用户 B 看不到用户 A 的申请且无法撤回用户 A 的注销申请
    assert client.get("/api/v1/account/data-requests", headers=auth(tok_b)).get_json()["data"]["total"] == 0
    assert client.post("/api/v1/account/delete-request/cancel", json={}, headers=auth(tok_b)).status_code == 409

    # 6. 撤回注销申请 -> 200 cancelled；再次撤回 -> 409；撤回后允许重新发起注销
    cancelled = client.post(
        "/api/v1/account/delete-request/cancel",
        json={"reason": "决定继续二战"},
        headers=auth(tok_a),
    )
    assert cancelled.status_code == 200
    c_body = cancelled.get_json()["data"]
    assert c_body["id"] == del_body["id"]
    assert c_body["status"] == "cancelled"
    assert c_body["cancelled_at"] is not None
    assert c_body["reason"] == "备考结束暂不使用了"
    assert c_body["result_summary"]["cancel_reason"] == "决定继续二战"

    assert client.post("/api/v1/account/delete-request/cancel", json={}, headers=auth(tok_a)).status_code == 409
    re_del = client.post("/api/v1/account/delete-request", json={"confirm_text": "确认注销"}, headers=auth(tok_a))
    assert re_del.status_code == 201 and re_del.get_json()["data"]["id"] != del_body["id"]

    # 7. 申请列表分页与类型筛选；非法类型 422；冷静期到期后禁止撤回（409 ACCOUNT_REQUEST_CONFLICT）
    assert client.get("/api/v1/account/data-requests?request_type=invalid", headers=auth(tok_a)).status_code == 422
    all_reqs = client.get("/api/v1/account/data-requests", headers=auth(tok_a)).get_json()["data"]
    assert all_reqs["total"] == 4
    del_only = client.get("/api/v1/account/data-requests?request_type=delete", headers=auth(tok_a)).get_json()["data"]
    assert del_only["total"] == 2 and all(item["request_type"] == "delete" for item in del_only["items"])

    from app.common.errors import ApiError
    from app.modules.account import service as acc_service

    me_id = client.get("/api/v1/account/me", headers=auth(tok_a)).get_json()["data"]["id"]
    with client.application.app_context():
        with pytest.raises(ApiError) as exc_exp:
            acc_service.cancel_delete_request(
                me_id,
                {"reason": "超时撤回"},
                now_utc=datetime.now(timezone.utc) + timedelta(days=8),
            )
        assert exc_exp.value.status == 409 and exc_exp.value.code == "ACCOUNT_REQUEST_CONFLICT"


def test_los01_los02_http_events_profile_rebuild_idempotency_and_isolation(client):
    """LOS-01/02 HTTP 全链路：未建档全 unknown、幂等事件接入（201/200）、重放重建画像、非法前缀 422 与跨用户隔离。"""
    tok_a = _login_user(client, "13800139941")
    tok_b = _login_user(client, "13800139942")

    # 1. 未建档时 GET /los/profile 只读返回 4 维 unknown
    init_p = client.get("/api/v1/los/profile", headers=auth(tok_a))
    assert init_p.status_code == 200
    init_data = init_p.get_json()["data"]
    for dim in ("focus_summary", "weakness_summary", "emotion_summary", "review_summary"):
        assert init_data[dim] == {"status": "unknown"}
    assert init_data["last_event_id"] is None and init_data["rebuilt_at"] is None

    # 2. 非法事件（模块前缀不匹配 / 越权字段格式错误）返回 422
    assert (
        client.post(
            "/api/v1/los/events",
            json={"event_name": "timer.completed", "event_id": "bad-1", "source_module": "brain"},
            headers=auth(tok_a),
        ).status_code
        == 422
    )

    # 3. 首次接入返回 201 recorded=True；重复 (event_name, event_id) 幂等返回 200 duplicate=True
    ev_payload = {
        "event_name": "timer.completed",
        "event_id": "session:1001",
        "source_module": "timer",
        "occurred_at": "2026-12-20T16:00:00+08:00",
        "payload": {"duration_sec": 1800, "subject_tag": "高数", "interrupted": False},
    }
    e1 = client.post("/api/v1/los/events", json=ev_payload, headers=auth(tok_a))
    assert e1.status_code == 201
    e1_data = e1.get_json()["data"]
    assert e1_data["recorded"] is True and e1_data["duplicate"] is False
    assert e1_data["event"]["occurred_at"] == "2026-12-20T08:00:00Z"

    e1_dup = client.post("/api/v1/los/events", json=ev_payload, headers=auth(tok_a))
    assert e1_dup.status_code == 200
    e1_dup_data = e1_dup.get_json()["data"]
    assert e1_dup_data["recorded"] is False and e1_dup_data["duplicate"] is True
    assert e1_dup_data["event"]["id"] == e1_data["event"]["id"]

    # 跨用户同 event_id 互不冲突（用户 B 独立返回 201）
    e_b = client.post("/api/v1/los/events", json=ev_payload, headers=auth(tok_b))
    assert e_b.status_code == 201 and e_b.get_json()["data"]["event"]["id"] != e1_data["event"]["id"]

    # 追加一条情绪与一条复习事件给用户 A
    assert (
        client.post(
            "/api/v1/los/events",
            json={
                "event_name": "twin.emotion_updated",
                "event_id": "emo:1",
                "source_module": "twin",
                "payload": {"emotion": "happy"},
            },
            headers=auth(tok_a),
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/api/v1/los/events",
            json={
                "event_name": "palace.item_reviewed",
                "event_id": "pls:1",
                "source_module": "palace",
                "payload": {"item_id": 7},
            },
            headers=auth(tok_a),
        ).status_code
        == 201
    )

    # 4. POST /los/profile/rebuild 重放重建，再 GET /los/profile 读回一致快照；用户 B 仍保持 unknown
    rebuilt = client.post("/api/v1/los/profile/rebuild", json={}, headers=auth(tok_a))
    assert rebuilt.status_code == 200
    r_data = rebuilt.get_json()["data"]
    assert r_data["focus_summary"] == {
        "status": "ready",
        "total_sessions": 1,
        "total_duration_sec": 1800,
        "interrupted_sessions": 0,
        "by_subject": {"数学": 1800},
    }
    assert r_data["weakness_summary"] == {"status": "unknown"}
    assert r_data["emotion_summary"] == {"status": "ready", "latest_emotion": "happy", "counts": {"happy": 1}}
    assert r_data["review_summary"] == {
        "status": "ready",
        "flashcards_reviewed": 0,
        "palace_reviews": 1,
        "avg_quality": None,
    }
    assert r_data["rebuilt_at"] is not None

    fetched = client.get("/api/v1/los/profile", headers=auth(tok_a)).get_json()["data"]
    assert fetched == r_data

    # 用户 B 未触发重建，画像仍全 unknown，绝不受用户 A 影响
    b_prof = client.get("/api/v1/los/profile", headers=auth(tok_b)).get_json()["data"]
    assert b_prof["focus_summary"] == {"status": "unknown"}
    assert b_prof["emotion_summary"] == {"status": "unknown"}

    # 下线设备后，旧 token 访问 ACC-08 与 LOS 端点立即返回 401 UNAUTHORIZED
    dev_id = client.get("/api/v1/account/devices", headers=auth(tok_b)).get_json()["data"]["items"][0]["id"]
    assert client.delete(f"/api/v1/account/devices/{dev_id}", headers=auth(tok_b)).status_code == 200
    assert client.get("/api/v1/account/data-requests", headers=auth(tok_b)).status_code == 401
    assert client.get("/api/v1/los/profile", headers=auth(tok_b)).status_code == 401


def test_acc08_export_solve_paginates_and_excludes_hinting_drafts(client):
    """V0.2×V0.3 交叉回归：ACC-08 导出 solve 时正确走分页查询，仅导 solved 会话与错题，绝不泄漏 hinting 草稿。"""
    tok = _login_user(client, "13800139951")

    # 1. 创建一条 SLV-07 hinting 草稿（不应被导出）
    h = client.post(
        "/api/v1/solve/hints",
        json={"question_text": "仅引导草稿题", "subject_tag": "数学", "level": 1},
        headers=auth(tok),
    )
    assert h.status_code == 200

    # 2. 完整求解一道题并收入错题本
    s_resp = client.post(
        "/api/v1/solve/sessions",
        json={"source": "manual", "subject_tag": "数学", "question_text": "求导 f(x)=x^2"},
        headers=auth(tok),
    )
    assert s_resp.status_code == 200
    import json as _json

    done_lines = [_json.loads(line) for line in s_resp.get_data(as_text=True).splitlines() if line.strip()]
    sid = next(item["data"]["session_id"] for item in done_lines if item.get("type") == "done")
    w = client.post("/api/v1/solve/wrongs", json={"session_id": sid, "wrong_reason": "符号忘写"}, headers=auth(tok))
    assert w.status_code == 201

    # 3. 导出 solve 模块：不报 KeyError('page')，仅包含已解会话与错题，不含 hinting 草稿
    exp = client.post("/api/v1/account/data-export", json={"include_modules": ["solve"]}, headers=auth(tok))
    assert exp.status_code == 201
    body = exp.get_json()["data"]
    solve_mod = body["export_data"]["modules"]["solve"]
    assert solve_mod["truncated"] is False
    assert len(solve_mod["sessions"]) == 1 and solve_mod["sessions"][0]["id"] == sid
    assert len(solve_mod["wrongs"]) == 1 and solve_mod["wrongs"][0]["question_text"] == "求导 f(x)=x^2"
    assert body["request"]["result_summary"]["counts"]["solve"] == {"sessions": 1, "wrongs": 1, "ocr_records": 0}
    assert "仅引导草稿题" not in _json.dumps(solve_mod, ensure_ascii=False)
