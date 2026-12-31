"""los 仓储层：所有查询强绑定 user_id，严禁跨模块查表/JOIN，不在 repo 层 commit。"""

from sqlalchemy import func

from app.extensions import db
from app.modules.los.models import LosEvent, LosProfile, LosRule, LosSignal, LosSignalFeedback, utcnow_naive


def insert_event(
    user_id: int,
    *,
    event_name: str,
    event_id: str,
    source_module: str,
    schema_version: str = "v1",
    payload: dict | None = None,
    occurred_at=None,
) -> LosEvent:
    now = utcnow_naive()
    ev = LosEvent(
        user_id=user_id,
        event_name=event_name,
        event_id=event_id,
        source_module=source_module,
        schema_version=schema_version,
        payload=dict(payload or {}),
        occurred_at=occurred_at or now,
        created_at=now,
    )
    db.session.add(ev)
    db.session.flush()
    return ev


def get_event_by_dedup(user_id: int, event_name: str, event_id: str, *, for_update: bool = False) -> LosEvent | None:
    stmt = db.select(LosEvent).where(
        LosEvent.user_id == user_id,
        LosEvent.event_name == event_name,
        LosEvent.event_id == event_id,
    )
    if for_update:
        stmt = stmt.with_for_update()
    return db.session.execute(stmt).scalar_one_or_none()


def list_events(user_id: int, *, limit: int = 5000) -> list[LosEvent]:
    """按最新优先取最近 limit 条再反转为正序，避免活跃用户超过上限后静默丢弃最新事件。"""
    rows = (
        db.session.execute(
            db.select(LosEvent)
            .where(LosEvent.user_id == user_id)
            .order_by(LosEvent.occurred_at.desc(), LosEvent.id.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )
    rows.reverse()
    return rows


def get_profile(user_id: int, *, for_update: bool = False) -> LosProfile | None:
    stmt = db.select(LosProfile).where(LosProfile.user_id == user_id)
    if for_update:
        stmt = stmt.with_for_update()
    return db.session.execute(stmt).scalar_one_or_none()


def upsert_profile(user_id: int, snapshot: dict, *, now=None) -> LosProfile:
    now = now or utcnow_naive()
    profile = get_profile(user_id, for_update=True)
    if profile is None:
        profile = LosProfile(
            user_id=user_id,
            focus_summary=snapshot["focus_summary"],
            weakness_summary=snapshot["weakness_summary"],
            emotion_summary=snapshot["emotion_summary"],
            review_summary=snapshot["review_summary"],
            last_event_id=snapshot.get("last_event_id"),
            rebuilt_at=now,
            created_at=now,
            updated_at=now,
        )
        db.session.add(profile)
        db.session.flush()
        return profile

    profile.focus_summary = snapshot["focus_summary"]
    profile.weakness_summary = snapshot["weakness_summary"]
    profile.emotion_summary = snapshot["emotion_summary"]
    profile.review_summary = snapshot["review_summary"]
    profile.last_event_id = snapshot.get("last_event_id")
    profile.rebuilt_at = now
    profile.updated_at = now
    db.session.flush()
    return profile


def list_rules(*, enabled_only: bool = False) -> list[LosRule]:
    """查询全局决策规则字典，按 priority DESC, id ASC 排序。（LOS-03）"""
    stmt = db.select(LosRule)
    if enabled_only:
        stmt = stmt.where(LosRule.enabled.is_(True))
    stmt = stmt.order_by(LosRule.priority.desc(), LosRule.id.asc())
    return db.session.execute(stmt).scalars().all()


def list_signals(
    user_id: int,
    *,
    target_module: str | None = None,
    status: str | None = None,
    active_only: bool = False,
    now=None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[LosSignal], int, int]:
    """分页查询本人决策信号，返回 (items, total, pending_count)。（LOS-05）"""
    now = now or utcnow_naive()
    conditions = [LosSignal.user_id == user_id]
    if target_module:
        conditions.append(LosSignal.target_module == target_module)
    if status:
        conditions.append(LosSignal.status == status)
    if active_only:
        conditions.append(LosSignal.status.in_(("pending", "delivered")))
        conditions.append((LosSignal.expires_at.is_(None)) | (LosSignal.expires_at > now))

    total = int(db.session.execute(db.select(func.count()).select_from(LosSignal).where(*conditions)).scalar() or 0)
    pending_count = int(
        db.session.execute(
            db.select(func.count())
            .select_from(LosSignal)
            .where(
                LosSignal.user_id == user_id,
                LosSignal.status.in_(("pending", "delivered")),
                (LosSignal.expires_at.is_(None)) | (LosSignal.expires_at > now),
            )
        ).scalar()
        or 0
    )
    items = (
        db.session.execute(
            db.select(LosSignal)
            .where(*conditions)
            .order_by(LosSignal.priority.desc(), LosSignal.created_at.desc(), LosSignal.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        .scalars()
        .all()
    )
    return items, total, pending_count


def get_signal_by_id(user_id: int, signal_id: int, *, for_update: bool = False) -> LosSignal | None:
    """按主键 + user_id 查询本人决策信号。（LOS-06）"""
    stmt = db.select(LosSignal).where(LosSignal.id == signal_id, LosSignal.user_id == user_id)
    if for_update:
        stmt = stmt.with_for_update()
    return db.session.execute(stmt).scalar_one_or_none()


def get_feedback_by_signal(user_id: int, signal_id: int, *, for_update: bool = False) -> LosSignalFeedback | None:
    """按 (user_id, signal_id) 查单条闭环反馈。（LOS-06）"""
    stmt = db.select(LosSignalFeedback).where(
        LosSignalFeedback.user_id == user_id,
        LosSignalFeedback.signal_id == signal_id,
    )
    if for_update:
        stmt = stmt.with_for_update()
    return db.session.execute(stmt).scalar_one_or_none()
