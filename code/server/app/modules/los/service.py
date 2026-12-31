"""los 服务层（V0.3）：提供 LOS-01 幂等事件接入/非阻断内部钩子与 LOS-02 单向学情画像读取及重放重建。"""

from datetime import timezone
import logging

from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.modules.account import service as account_service
from app.modules.los import projector, repository
from app.modules.los.models import utcnow_naive

logger = logging.getLogger(__name__)

# V1.0 冻结内置 5 条决策规则字典（LOS-03/04/07 真源）
DEFAULT_LOS_RULES: tuple[dict, ...] = (
    {
        "code": "crushed_care",
        "name": "低落情绪安抚护栏",
        "description": "当最近情绪为 crushed 时发出安抚关怀信号，并抑制当日全部催学/加压信号。",
        "target_module": "twin",
        "signal_type": "emotional_care",
        "condition_config": {"emotion": "crushed", "suppress_study_signals": True},
        "cooldown_hours": 24,
        "daily_limit": 1,
        "priority": 100,
        "enabled": True,
    },
    {
        "code": "focus_high_interrupt",
        "name": "高中断专注调优",
        "description": "累计完成 ≥2 次专注且中断率 ≥50% 时，建议缩短单轮专注时长至 15–20 分钟。",
        "target_module": "timer",
        "signal_type": "focus_adjust",
        "condition_config": {"min_sessions": 2, "min_interrupt_rate": 0.5, "suggested_minutes": 15},
        "cooldown_hours": 24,
        "daily_limit": 1,
        "priority": 80,
        "enabled": True,
    },
    {
        "code": "weakness_subject_drill",
        "name": "薄弱科目错题巩固",
        "description": "新增错题数大于已掌握数且存在高频错题科目时，推荐优先重做错题或练变式题。",
        "target_module": "solve",
        "signal_type": "wrong_drill",
        "condition_config": {"require_unmastered_gap": True},
        "cooldown_hours": 24,
        "daily_limit": 1,
        "priority": 70,
        "enabled": True,
    },
    {
        "code": "flashcard_low_retention",
        "name": "闪卡记忆巩固提醒",
        "description": "闪卡复习 ≥3 次且平均自评 <3.0 时，建议优先清空今日待复习闪卡队列。",
        "target_module": "brain",
        "signal_type": "flashcard_review",
        "condition_config": {"min_flashcards_reviewed": 3, "max_avg_quality": 3.0},
        "cooldown_hours": 24,
        "daily_limit": 1,
        "priority": 65,
        "enabled": True,
    },
    {
        "code": "palace_review_nudge",
        "name": "记忆宫殿温习引导",
        "description": "已有学习活动但宫殿复习次数为 0 时，引导进入记忆宫殿复习已绑定资料。",
        "target_module": "palace",
        "signal_type": "palace_review",
        "condition_config": {"max_palace_reviews": 0},
        "cooldown_hours": 24,
        "daily_limit": 1,
        "priority": 50,
        "enabled": True,
    },
)


def _normalize_utc_naive(dt):
    if dt is None:
        base = utcnow_naive()
    elif dt.tzinfo is not None:
        base = dt.astimezone(timezone.utc).replace(tzinfo=None)
    else:
        base = dt
    return base.replace(microsecond=(base.microsecond // 1000) * 1000)


def _empty_profile_dict() -> dict:
    return {
        "focus_summary": {"status": "unknown"},
        "weakness_summary": {"status": "unknown"},
        "emotion_summary": {"status": "unknown"},
        "review_summary": {"status": "unknown"},
        "last_event_id": None,
        "rebuilt_at": None,
        "updated_at": None,
    }


def ingest_event(user_id: int, payload: dict) -> tuple[dict, int]:
    """LOS-01 HTTP 端点服务：校验账号态并幂等写入学习事件，新事件返回 201、重复事件返回 200。"""
    account_service.ensure_active_user(user_id)
    occurred_naive = _normalize_utc_naive(payload.get("occurred_at"))
    event_name = payload["event_name"]
    event_id = payload["event_id"]

    try:
        with db.session.begin_nested():
            ev = repository.insert_event(
                user_id,
                event_name=event_name,
                event_id=event_id,
                source_module=payload["source_module"],
                schema_version=payload.get("schema_version") or "v1",
                payload=payload.get("payload") or {},
                occurred_at=occurred_naive,
            )
            ev_dict = ev.to_dict()
        db.session.commit()
        return {"recorded": True, "duplicate": False, "event": ev_dict}, 201
    except IntegrityError:
        existing = repository.get_event_by_dedup(user_id, event_name, event_id, for_update=True)
        if existing is None:
            db.session.rollback()
            raise
        ev_dict = existing.to_dict()
        db.session.commit()
        return {"recorded": False, "duplicate": True, "event": ev_dict}, 200
    except Exception:
        db.session.rollback()
        raise


def get_profile(user_id: int) -> dict:
    """LOS-02：只读查询本人统一学情画像投影（未建档返回全维度 unknown，绝不写库）。"""
    account_service.ensure_active_user(user_id)
    profile = repository.get_profile(user_id)
    return profile.to_dict() if profile is not None else _empty_profile_dict()


def rebuild_profile(user_id: int) -> dict:
    """LOS-02：校验账号态并基于本人 los_event 事件流重放重建统一学情画像。"""
    account_service.ensure_active_user(user_id)
    return rebuild_profile_snapshot(user_id, commit=True)


def record_event(
    user_id: int,
    *,
    event_name: str,
    event_id: str,
    source_module: str,
    payload: dict | None = None,
    schema_version: str = "v1",
    occurred_at=None,
    commit: bool = False,
) -> dict:
    """供内部模块或后续 LOS-01 路由安全写入幂等事件：SAVEPOINT 隔离，冲突或异常绝不反向阻断主业务。"""
    occurred_naive = _normalize_utc_naive(occurred_at)
    try:
        with db.session.begin_nested():
            ev = repository.insert_event(
                user_id,
                event_name=event_name,
                event_id=event_id,
                source_module=source_module,
                schema_version=schema_version,
                payload=payload,
                occurred_at=occurred_naive,
            )
            ev_id = ev.id
        if commit:
            db.session.commit()
        return {"recorded": True, "duplicate": False, "event_pk": ev_id}
    except IntegrityError:
        # MySQL REPEATABLE READ 下 SAVEPOINT 回滚不刷新读快照，必须用 FOR UPDATE 当前读找回已提交冲突行
        existing = repository.get_event_by_dedup(user_id, event_name, event_id, for_update=True)
        return {"recorded": False, "duplicate": True, "event_pk": existing.id if existing else None}
    except Exception:
        logger.warning("los record_event failed non-fatally: event_name=%s", event_name, exc_info=True)
        return {"recorded": False, "duplicate": False, "event_pk": None}


def rebuild_profile_snapshot(user_id: int, *, commit: bool = True) -> dict:
    """基于本人 los_event 事件流重放重建统一学情画像投影（纯 dict 返回，绝不反向写其他业务表）。"""
    # 若画像行已存在，先锁行再读事件流串行化并发重放；若并发首次建行撞唯一键则锁行重读事件流再更新
    repository.get_profile(user_id, for_update=True)
    events = repository.list_events(user_id)
    snapshot = projector.project_events(events)
    now = _normalize_utc_naive(None)
    try:
        with db.session.begin_nested():
            profile = repository.upsert_profile(user_id, snapshot, now=now)
    except IntegrityError:
        repository.get_profile(user_id, for_update=True)
        snapshot = projector.project_events(repository.list_events(user_id))
        profile = repository.upsert_profile(user_id, snapshot, now=now)
    result = profile.to_dict()
    if commit:
        db.session.commit()
    return result


def get_active_signals_for_module(user_id: int, target_module: str, *, limit: int = 3) -> list[dict]:
    """跨模块只读钩子（供 timer/solve/palace/twin/brain 读取本人待消费反哺信号，仅返回纯 dict，绝不写库）。"""
    safe_limit = max(1, min(int(limit), 10))
    items, _, _ = repository.list_signals(
        user_id,
        target_module=target_module,
        active_only=True,
        page=1,
        page_size=safe_limit,
    )
    return [item.to_dict() for item in items]


def list_rules(user_id: int) -> dict:
    """LOS-03：查询生效中的学习决策规则字典（V1.0 实装）。"""
    raise NotImplementedError("los.list_rules 待 V1.0 实现（LOS-03）")


def evaluate_decisions(user_id: int, payload: dict, *, client_tz=None) -> dict:
    """LOS-04/07：执行规则决策 + 冷却频控 + 可选 AI 建议润色（失败降级规则，V1.0 实装）。"""
    raise NotImplementedError("los.evaluate_decisions 待 V1.0 实现（LOS-04/07）")


def list_signals(user_id: int, params: dict) -> dict:
    """LOS-05：分页查询本人决策信号列表（V1.0 实装）。"""
    raise NotImplementedError("los.list_signals 待 V1.0 实现（LOS-05）")


def submit_signal_feedback(user_id: int, signal_id: int, payload: dict) -> dict:
    """LOS-06：提交信号采纳/忽略/完成反馈（V1.0 实装）。"""
    raise NotImplementedError("los.submit_signal_feedback 待 V1.0 实现（LOS-06）")


def get_signal_stats(user_id: int, params: dict) -> dict:
    """LOS-06：信号闭环效果与采纳率统计（样本不足 <5 显式标 sufficient_sample=false，V1.0 实装）。"""
    raise NotImplementedError("los.get_signal_stats 待 V1.0 实现（LOS-06）")
