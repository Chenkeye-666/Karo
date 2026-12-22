"""los 仓储层：所有查询强绑定 user_id，严禁跨模块查表/JOIN，不在 repo 层 commit。"""

from app.extensions import db
from app.modules.los.models import LosEvent, LosProfile, utcnow_naive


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
    q = LosEvent.query.filter_by(user_id=user_id, event_name=event_name, event_id=event_id)
    if for_update:
        q = q.with_for_update()
    return q.first()


def list_events(user_id: int, *, limit: int = 5000) -> list[LosEvent]:
    """按最新优先取最近 limit 条再反转为正序，避免活跃用户超过上限后静默丢弃最新事件。"""
    rows = (
        LosEvent.query.filter_by(user_id=user_id)
        .order_by(LosEvent.occurred_at.desc(), LosEvent.id.desc())
        .limit(limit)
        .all()
    )
    rows.reverse()
    return rows


def get_profile(user_id: int, *, for_update: bool = False) -> LosProfile | None:
    q = LosProfile.query.filter_by(user_id=user_id)
    if for_update:
        q = q.with_for_update()
    return q.first()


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
