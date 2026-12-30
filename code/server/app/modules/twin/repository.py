"""twin 数据访问层：所有查询必须带 user_id 过滤，禁止跨模块查表，不在本层 commit。"""

import logging

from sqlalchemy import case, func
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.modules.twin.models import NotificationLog, TwinMemory, TwinMessage, TwinProfile, utcnow_naive

logger = logging.getLogger(__name__)


def get_twin_profile(user_id, *, for_update=False):
    """按 user_id 查 twin_profile。（TWN-02 / TWN-07）"""
    stmt = db.select(TwinProfile).where(TwinProfile.user_id == user_id)
    if for_update:
        stmt = stmt.with_for_update()
    return db.session.execute(stmt).scalar_one_or_none()


def create_twin_profile(
    user_id,
    *,
    avatar_id="a1",
    personality=None,
    catchphrases=None,
    weakness=None,
    emotion="calm",
    intimacy=0,
    mood_today="",
    now=None,
):
    """创建 twin_profile 并 flush（不 commit）。"""
    ts = now or utcnow_naive()
    profile = TwinProfile(
        user_id=user_id,
        avatar_id=avatar_id,
        personality=list(personality or []),
        catchphrases=list(catchphrases or []),
        weakness=list(weakness or []),
        emotion=emotion,
        intimacy=intimacy,
        mood_today=mood_today,
        created_at=ts,
        updated_at=ts,
    )
    db.session.add(profile)
    db.session.flush()
    return profile


def increment_intimacy(user_id, delta, now=None):
    """原子累加亲密度（只增不减，避免并发丢失更新；不 commit）。（TWN-07）"""
    ts = now or utcnow_naive()
    base = case((TwinProfile.intimacy < 0, 0), else_=TwinProfile.intimacy)
    res = db.session.execute(
        db.update(TwinProfile)
        .where(TwinProfile.user_id == user_id)
        .values(intimacy=base + int(delta), updated_at=ts)
    )
    return res.rowcount


def claim_daily_login_intimacy(user_id, local_date, delta, now=None):
    """按客户端自然日单调递增原子抢占 daily_login 亲密度（防同日重刷与时区回退刷分；不 commit）。（TWN-07）"""
    ts = now or utcnow_naive()
    base = case((TwinProfile.intimacy < 0, 0), else_=TwinProfile.intimacy)
    res = db.session.execute(
        db.update(TwinProfile)
        .where(
            TwinProfile.user_id == user_id,
            TwinProfile.last_daily_login_date < local_date,
        )
        .values(
            intimacy=base + int(delta),
            last_daily_login_date=local_date,
            updated_at=ts,
        )
    )
    return res.rowcount == 1


def get_latest_user_message_emotion_between(user_id, start_utc, end_utc):
    """查询指定 UTC 区间内用户最新一条消息的情绪标签（对齐 idx_msg_user_time 索引）。（TWN-05）"""
    return db.session.execute(
        db.select(TwinMessage.emotion)
        .where(
            TwinMessage.user_id == user_id,
            TwinMessage.role == "user",
            TwinMessage.created_at >= start_utc,
            TwinMessage.created_at < end_utc,
        )
        .order_by(TwinMessage.created_at.desc(), TwinMessage.id.desc())
        .limit(1)
    ).scalar_one_or_none()


def list_twin_messages(user_id, *, before_id=None, limit=20):
    """按 id 倒序游标分页查询 twin_message，多查 1 条判断是否存在下一页。（TWN-08）"""
    stmt = db.select(TwinMessage).where(TwinMessage.user_id == user_id)
    if before_id is not None:
        stmt = stmt.where(TwinMessage.id < before_id)
    stmt = stmt.order_by(TwinMessage.id.desc()).limit(limit + 1)
    rows = db.session.execute(stmt).scalars().all()
    has_more = len(rows) > limit
    items = rows[:limit]
    next_before_id = items[-1].id if has_more and items else None
    return items, next_before_id


def get_recent_twin_messages(user_id, limit=20):
    """读取最近 N 条消息（默认近 10 轮 = 20 条），按 id 升序返回供组装对话上下文。（TWN-03）"""
    stmt = (
        db.select(TwinMessage)
        .where(TwinMessage.user_id == user_id)
        .order_by(TwinMessage.id.desc())
        .limit(limit)
    )
    rows = db.session.execute(stmt).scalars().all()
    rows.reverse()
    return rows


def add_twin_message_pair(
    user_id,
    *,
    user_content,
    assistant_content,
    emotion="",
    user_created_at=None,
    assistant_created_at=None,
):
    """在同一事务中按顺序插入 user 与 assistant 两条消息并 flush（不 commit）。（TWN-03）"""
    u_ts = user_created_at or utcnow_naive()
    a_ts = assistant_created_at or utcnow_naive()
    if a_ts < u_ts:
        a_ts = u_ts

    user_msg = TwinMessage(
        user_id=user_id,
        role="user",
        content=user_content,
        emotion=emotion,
        created_at=u_ts,
    )
    db.session.add(user_msg)
    db.session.flush()

    assistant_msg = TwinMessage(
        user_id=user_id,
        role="assistant",
        content=assistant_content,
        emotion=emotion,
        created_at=a_ts,
    )
    db.session.add(assistant_msg)
    db.session.flush()
    return user_msg, assistant_msg


def get_latest_message_time(user_id):
    """查询用户最近一条消息的 UTC 时间（对齐 idx_msg_user_time 索引，供 TWN-06 间隔评估）。"""
    return db.session.execute(
        db.select(TwinMessage.created_at)
        .where(TwinMessage.user_id == user_id)
        .order_by(TwinMessage.created_at.desc(), TwinMessage.id.desc())
        .limit(1)
    ).scalar_one_or_none()


def list_twin_memories(user_id, *, limit=200):
    """按 updated_at DESC, id DESC 查询本人全部长期记忆（最多 limit 条）。（TWN-04）"""
    return (
        db.session.execute(
            db.select(TwinMemory)
            .where(TwinMemory.user_id == user_id)
            .order_by(TwinMemory.updated_at.desc(), TwinMemory.id.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )


def upsert_twin_memory(
    user_id,
    *,
    memory_type,
    content,
    content_hash,
    source_message_id=None,
    max_items=200,
    now=None,
):
    """按 (user_id, content_hash) 幂等写入或刷新长期记忆，并维持单用户 <= max_items 上限（不 commit）。（TWN-04）"""
    ts = now or utcnow_naive()
    existing = db.session.execute(
        db.select(TwinMemory).where(
            TwinMemory.user_id == user_id,
            TwinMemory.content_hash == content_hash,
        )
    ).scalar_one_or_none()

    if existing is not None:
        existing.updated_at = ts
        if source_message_id is not None:
            existing.source_message_id = source_message_id
        db.session.flush()
        return existing

    mem = TwinMemory(
        user_id=user_id,
        memory_type=memory_type,
        content=content,
        content_hash=content_hash,
        source_message_id=source_message_id,
        created_at=ts,
        updated_at=ts,
    )
    try:
        with db.session.begin_nested():
            db.session.add(mem)
            db.session.flush()
    except IntegrityError:
        # MySQL REPEATABLE READ 下 SAVEPOINT 回滚不刷新读快照，必须走当前读（FOR UPDATE）穿透旧快照
        existing = db.session.execute(
            db.select(TwinMemory)
            .where(
                TwinMemory.user_id == user_id,
                TwinMemory.content_hash == content_hash,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if existing is not None:
            existing.updated_at = ts
            if source_message_id is not None:
                existing.source_message_id = source_message_id
            db.session.flush()
            return existing
        # 极端并发下刚被淘汰或外部删行时仅记日志，绝不因辅助记忆写入冲突回滚主对话消息
        logger.warning("twin_memory concurrent upsert skipped after IntegrityError: user_id=%s", user_id)
        return None

    total = db.session.execute(
        db.select(func.count(TwinMemory.id)).where(TwinMemory.user_id == user_id)
    ).scalar() or 0
    if max_items > 0 and total > max_items:
        overflow = int(total - max_items)
        stale_ids = (
            db.session.execute(
                db.select(TwinMemory.id)
                .where(TwinMemory.user_id == user_id)
                .order_by(TwinMemory.updated_at.asc(), TwinMemory.id.asc())
                .limit(overflow)
            )
            .scalars()
            .all()
        )
        if stale_ids:
            db.session.execute(
                db.delete(TwinMemory).where(
                    TwinMemory.user_id == user_id,
                    TwinMemory.id.in_(stale_ids),
                )
            )
    return mem


def search_twin_memory(user_id, payload=None):
    """兼容旧签名入口：查本人全部长期记忆供 service 层 BM25+ 排序。（TWN-04）"""
    del payload
    return list_twin_memories(user_id)


def paginate_twin_memories(user_id, *, memory_type=None, page=1, page_size=20):
    """按 created_at DESC, id DESC 分页查询本人长期记忆，支持 memory_type 筛选，返回 (items, total)。（TWN-04）"""
    filters = [TwinMemory.user_id == user_id]
    if memory_type:
        filters.append(TwinMemory.memory_type == memory_type)

    total = db.session.execute(db.select(func.count(TwinMemory.id)).where(*filters)).scalar() or 0
    offset = (page - 1) * page_size
    items = (
        db.session.execute(
            db.select(TwinMemory)
            .where(*filters)
            .order_by(TwinMemory.created_at.desc(), TwinMemory.id.desc())
            .offset(offset)
            .limit(page_size)
        )
        .scalars()
        .all()
    )
    return items, int(total)


def delete_twin_memory(user_id, memory_id):
    """原子删除本人指定单条长期记忆（带 user_id 过滤，不 commit）。（TWN-04）"""
    res = db.session.execute(
        db.delete(TwinMemory).where(
            TwinMemory.user_id == user_id,
            TwinMemory.id == memory_id,
        )
    )
    return res.rowcount == 1


def count_notifications_for_day(user_id, local_date):
    """统计用户在指定客户端自然日已发主动消息数。（TWN-06）"""
    return int(
        db.session.execute(
            db.select(func.count(NotificationLog.id)).where(
                NotificationLog.user_id == user_id,
                NotificationLog.local_date == local_date,
            )
        ).scalar()
        or 0
    )


def count_notifications_since(user_id, since_utc):
    """统计用户在滚动时间窗口内已发主动消息数（防跨时区切换绕过日上限）。（TWN-06）"""
    return int(
        db.session.execute(
            db.select(func.count(NotificationLog.id)).where(
                NotificationLog.user_id == user_id,
                NotificationLog.created_at >= since_utc,
            )
        ).scalar()
        or 0
    )


def has_recent_notification_for_scene(user_id, scene, since_utc):
    """检查同类主动消息是否仍在冷却期内。（TWN-06）"""
    row = db.session.execute(
        db.select(NotificationLog.id)
        .where(
            NotificationLog.user_id == user_id,
            NotificationLog.scene == scene,
            NotificationLog.created_at >= since_utc,
        )
        .limit(1)
    ).scalar_one_or_none()
    return row is not None


def create_notification_log(user_id, *, scene, title, content, local_date, status="delivered", now=None):
    """写入主动消息发送日志并 flush（不 commit）。（TWN-06）"""
    ts = now or utcnow_naive()
    rec = NotificationLog(
        user_id=user_id,
        scene=scene,
        title=title,
        content=content,
        local_date=local_date,
        status=status,
        created_at=ts,
    )
    db.session.add(rec)
    db.session.flush()
    return rec


def list_proactive_messages(user_id, *, limit=20):
    """按 id 倒序查询本人最近主动消息列表（必须带 user_id）。（TWN-06）"""
    return (
        db.session.execute(
            db.select(NotificationLog)
            .where(NotificationLog.user_id == user_id)
            .order_by(NotificationLog.id.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )


def get_twin_mood(user_id):
    """查 twin_profile.emotion/mood_today；必须带 user_id。（TWN-05）"""
    return get_twin_profile(user_id)
