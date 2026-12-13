"""twin 数据访问层：所有查询必须带 user_id 过滤，禁止跨模块查表，不在本层 commit。"""

from sqlalchemy import case

from app.extensions import db
from app.modules.twin.models import TwinMessage, TwinProfile, utcnow_naive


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


def search_twin_memory(user_id, payload):
    """查 twin_memory（user_id + 向量相似度）；必须带 user_id。（TWN-04，后续版本）"""
    raise NotImplementedError("twin.search_twin_memory 待实现（TWN-04）")


def list_proactive_messages(user_id):
    """查 twin 主动消息（user_id + 时段）；必须带 user_id。（TWN-06，后续版本）"""
    raise NotImplementedError("twin.list_proactive_messages 待实现（TWN-06）")


def get_twin_mood(user_id):
    """查 twin_profile.emotion/mood_today；必须带 user_id。（TWN-05，后续版本）"""
    raise NotImplementedError("twin.get_twin_mood 待实现（TWN-05）")
