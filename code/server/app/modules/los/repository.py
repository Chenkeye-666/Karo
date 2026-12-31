"""los 仓储层：所有查询强绑定 user_id，严禁跨模块查表/JOIN，不在 repo 层 commit。"""

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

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


def get_latest_event_id(user_id: int) -> int | None:
    """查询本人最新一条学习事件主键，用于判断是否需要刷新学情画像投影。"""
    val = db.session.execute(db.select(func.max(LosEvent.id)).where(LosEvent.user_id == user_id)).scalar()
    return int(val) if val is not None else None


def list_rules(*, enabled_only: bool = False) -> list[LosRule]:
    """查询全局决策规则字典，按 priority DESC, id ASC 排序。（LOS-03）"""
    stmt = db.select(LosRule)
    if enabled_only:
        stmt = stmt.where(LosRule.enabled.is_(True))
    stmt = stmt.order_by(LosRule.priority.desc(), LosRule.id.asc())
    return db.session.execute(stmt).scalars().all()


def ensure_default_rules(default_rules: tuple[dict, ...] | list[dict]) -> bool:
    """幂等补种缺失的内置决策规则（绝不覆盖已有配置）；有新增返回 True，零写入返回 False。"""
    existing_codes = set(db.session.execute(db.select(LosRule.code)).scalars().all())
    missing = [r for r in default_rules if r["code"] not in existing_codes]
    if not missing:
        return False

    inserted_any = False
    now = utcnow_naive()
    for r in missing:
        try:
            with db.session.begin_nested():
                db.session.add(
                    LosRule(
                        code=r["code"],
                        name=r["name"],
                        description=r.get("description", ""),
                        target_module=r["target_module"],
                        signal_type=r["signal_type"],
                        condition_config=dict(r.get("condition_config") or {}),
                        cooldown_hours=int(r.get("cooldown_hours", 24)),
                        daily_limit=int(r.get("daily_limit", 1)),
                        priority=int(r.get("priority", 50)),
                        enabled=bool(r.get("enabled", True)),
                        created_at=now,
                        updated_at=now,
                    )
                )
                db.session.flush()
                inserted_any = True
        except IntegrityError:
            # 并发冷启动撞 uk_los_rule_code：SAVEPOINT 自动回滚，安全跳过
            continue
    return inserted_any


def expire_overdue_signals(user_id: int, now=None) -> int:
    """将本人已超过 expires_at 的 pending/delivered 信号批量置为 expired（写路径调用）。"""
    now = now or utcnow_naive()
    res = db.session.execute(
        db.update(LosSignal)
        .where(
            LosSignal.user_id == user_id,
            LosSignal.status.in_(("pending", "delivered")),
            LosSignal.expires_at.isnot(None),
            LosSignal.expires_at <= now,
        )
        .values(status="expired", updated_at=now)
    )
    return int(res.rowcount or 0)


def list_recent_signals(user_id: int, *, since_utc) -> list[LosSignal]:
    """查询本人在冷却/统计窗口内已生成的信号，用于频控与防时区绕过校验。"""
    return (
        db.session.execute(
            db.select(LosSignal)
            .where(LosSignal.user_id == user_id, LosSignal.created_at >= since_utc)
            .order_by(LosSignal.created_at.desc(), LosSignal.id.desc())
        )
        .scalars()
        .all()
    )


def insert_signal(
    user_id: int,
    *,
    rule_code: str,
    source: str,
    target_module: str,
    signal_type: str,
    title: str,
    content: str,
    action_payload: dict | None,
    evidence: dict | None,
    priority: int,
    dedup_key: str,
    expires_at,
    now=None,
) -> LosSignal:
    now = now or utcnow_naive()
    sig = LosSignal(
        user_id=user_id,
        rule_code=rule_code,
        source=source,
        target_module=target_module,
        signal_type=signal_type,
        title=title,
        content=content,
        action_payload=dict(action_payload or {}),
        evidence=dict(evidence or {}),
        priority=int(priority),
        status="pending",
        dedup_key=dedup_key,
        expires_at=expires_at,
        delivered_at=None,
        created_at=now,
        updated_at=now,
    )
    db.session.add(sig)
    db.session.flush()
    return sig


def list_active_signals(
    user_id: int,
    *,
    target_modules: list[str] | None = None,
    now=None,
    limit: int = 20,
) -> list[LosSignal]:
    """查询本人当前未过期的活跃信号（pending/delivered）。"""
    now = now or utcnow_naive()
    conditions = [
        LosSignal.user_id == user_id,
        LosSignal.status.in_(("pending", "delivered")),
        (LosSignal.expires_at.is_(None)) | (LosSignal.expires_at > now),
    ]
    if target_modules:
        conditions.append(LosSignal.target_module.in_(tuple(target_modules)))
    return (
        db.session.execute(
            db.select(LosSignal)
            .where(*conditions)
            .order_by(LosSignal.priority.desc(), LosSignal.created_at.desc(), LosSignal.id.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )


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
    """只读分页查询本人决策信号（按等效过期态一致过滤，不写库），返回 (items, total, pending_count)。（LOS-05）"""
    now = now or utcnow_naive()
    is_not_overdue = (LosSignal.expires_at.is_(None)) | (LosSignal.expires_at > now)
    is_overdue_active = LosSignal.status.in_(("pending", "delivered")) & LosSignal.expires_at.isnot(None) & (
        LosSignal.expires_at <= now
    )

    conditions = [LosSignal.user_id == user_id]
    if target_module:
        conditions.append(LosSignal.target_module == target_module)
    if status == "expired":
        conditions.append((LosSignal.status == "expired") | is_overdue_active)
    elif status in ("pending", "delivered"):
        conditions.append((LosSignal.status == status) & is_not_overdue)
    elif status:
        conditions.append(LosSignal.status == status)
    if active_only:
        conditions.append(LosSignal.status.in_(("pending", "delivered")) & is_not_overdue)

    total = int(db.session.execute(db.select(func.count()).select_from(LosSignal).where(*conditions)).scalar() or 0)
    pending_count = int(
        db.session.execute(
            db.select(func.count())
            .select_from(LosSignal)
            .where(
                LosSignal.user_id == user_id,
                LosSignal.status.in_(("pending", "delivered")),
                is_not_overdue,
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


def upsert_signal_feedback(
    user_id: int,
    signal_id: int,
    *,
    action: str,
    note: str,
    now=None,
) -> LosSignalFeedback:
    """写入或更新 (user_id, signal_id) 唯一闭环反馈记录（支持 accepted -> completed 演进）。"""
    now = now or utcnow_naive()
    existing = get_feedback_by_signal(user_id, signal_id, for_update=True)
    if existing is not None:
        existing.action = action
        if note:
            existing.note = note
        existing.created_at = now
        db.session.flush()
        return existing
    fb = LosSignalFeedback(
        user_id=user_id,
        signal_id=signal_id,
        action=action,
        note=note or "",
        created_at=now,
    )
    db.session.add(fb)
    db.session.flush()
    return fb


def list_signals_since(user_id: int, *, since_utc) -> list[LosSignal]:
    """按时间窗口只读查询本人全部信号用于 LOS-06 采纳率统计。"""
    return (
        db.session.execute(
            db.select(LosSignal)
            .where(LosSignal.user_id == user_id, LosSignal.created_at >= since_utc)
            .order_by(LosSignal.created_at.desc(), LosSignal.id.desc())
        )
        .scalars()
        .all()
    )
