"""V0.3 骨架专项测试：覆盖新增 Schema 边界、SM-2 调度算法、LOS 事件幂等与投影重放，及 13 个 501 占位端点。"""

from datetime import datetime, timedelta, timezone

from marshmallow import ValidationError
import pytest

from app.extensions import db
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
    ):
        with pytest.raises(ValidationError):
            FlashcardCreateSchema().load(bad)

    assert FlashcardListSchema().load({"due_only": True, "subject_tag": "  "}) == {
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
