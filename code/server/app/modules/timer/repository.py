"""timer 数据访问层：查询、构造并 add ORM 对象。

约定：
1. 只做数据访问，不写业务；状态机、时长结算、60 秒门槛、streak/连签规则一律在 service。
2. 事务在 service：本层禁止 commit / rollback。
3. 每个查询必须带 user_id 过滤，禁止跨模块查表。
4. 不抛 ApiError；返回 ORM 对象或标量，禁止把 Query 对象返回出去。
"""

from sqlalchemy import func, update

from app.extensions import db
from app.modules.timer.models import TimerCheckin, TimerMode, TimerSession, TimerStatus

MAX_INT64 = (1 << 63) - 1


def create_timer_session(user_id, mode, subject_tag, start_at, target_end_at, planned_sec=None):
    """构造 TimerSession 并 add（不 commit）；user_id 来自 JWT。planned_sec 仅番茄模式有值，focus / countdown 传 None。（TMR-01）"""
    session = TimerSession(
        user_id=user_id,
        mode=mode,
        planned_sec=planned_sec,
        subject_tag=subject_tag,
        status=TimerStatus.ONGOING,
        start_at=start_at,
        target_end_at=target_end_at,
        paused_at=None,
        paused_sec=0,
        duration_sec=None,
        interrupted=False,
        cutoff_by_max_duration=False,
        interrupt_count=0,
    )
    db.session.add(session)
    return session


def get_timer_session(user_id, session_id):
    """按 id + user_id 查 timer_session；无则 None。（TMR-01）"""
    if not isinstance(session_id, int) or session_id < 1 or session_id > MAX_INT64:
        return None
    return TimerSession.query.filter_by(id=session_id, user_id=user_id).first()


def get_active_timer_session(user_id):
    """查 user_id + status in (ongoing, paused)，按 id desc 取 1 条。（TMR-08）"""
    return (
        TimerSession.query.filter(
            TimerSession.user_id == user_id,
            TimerSession.status.in_([TimerStatus.ONGOING, TimerStatus.PAUSED]),
        )
        .order_by(TimerSession.id.desc())
        .first()
    )


def get_expired_countdown(user_id, now):
    """查 user_id + mode=countdown + status=ongoing + target_end_at <= now，按 id desc 取 1；无则 None。countdown 到点懒结算用（TMR-03）"""
    return (
        TimerSession.query.filter(
            TimerSession.user_id == user_id,
            TimerSession.mode == TimerMode.COUNTDOWN,
            TimerSession.status == TimerStatus.ONGOING,
            TimerSession.target_end_at <= now,
        )
        .order_by(TimerSession.id.desc())
        .first()
    )


def has_active_session(user_id):
    """判断 user_id 是否存在 ongoing/paused 会话（建会话守卫）。（TMR-01）"""
    exists = TimerSession.query.filter(
        TimerSession.user_id == user_id,
        TimerSession.status.in_([TimerStatus.ONGOING, TimerStatus.PAUSED]),
    ).exists()
    return bool(db.session.query(exists).scalar())


def lock_active_sessions(user_id) -> list:
    """MySQL 下对 (user_id, status) 索引区间加间隙锁并返回命中行；
    SQLite 不支持 FOR UPDATE（等价普通查询，写操作本身串行）。
    调用方以「返回列表是否为空」作为唯一判据，不要再叠加 has_active_session。"""
    return (
        TimerSession.query
        .filter(
            TimerSession.user_id == user_id,
            TimerSession.status.in_([TimerStatus.ONGOING, TimerStatus.PAUSED]),
        )
        .with_for_update()
        .all()
    )


def list_timer_sessions(user_id, limit, subject_tag=None):
    """查 completed/aborted 历史：subject_tag 可选精确匹配，按 id desc 限 limit。（TMR-08）"""
    query = TimerSession.query.filter(
        TimerSession.user_id == user_id,
        TimerSession.status.in_([TimerStatus.COMPLETED, TimerStatus.ABORTED]),
    )
    if subject_tag is not None:
        query = query.filter(TimerSession.subject_tag == subject_tag)
    total = query.count()
    items = query.order_by(TimerSession.id.desc()).limit(limit).all()
    return items, total


def get_checkin(user_id, checkin_date):
    """按 user_id + checkin_date 查签到记录；无则 None。（TMR-07）"""
    return TimerCheckin.query.filter_by(user_id=user_id, checkin_date=checkin_date).first()


def get_prev_checkin(user_id, before_date):
    """查 user_id 在 before_date 当天的签到（日期由 service 算好传入）。（TMR-07）"""
    return TimerCheckin.query.filter_by(user_id=user_id, checkin_date=before_date).first()


def count_checkins(user_id):
    """统计 user_id 的签到总条数。（TMR-07）"""
    return TimerCheckin.query.filter_by(user_id=user_id).count()


def list_checkins(user_id, limit=500):
    """查 user_id 全部签到，按 id desc 限 limit；返回 (items, total)。（ACC-08 导出只读）"""
    query = TimerCheckin.query.filter_by(user_id=user_id)
    total = query.count()
    items = query.order_by(TimerCheckin.id.desc()).limit(limit).all()
    return items, total


def max_streak(user_id):
    """统计 user_id 历史最高连签 streak，无签到返回 0。（PLS-06 只读指标）"""
    return int(
        db.session.query(func.coalesce(func.max(TimerCheckin.streak), 0))
        .filter(TimerCheckin.user_id == user_id)
        .scalar()
        or 0
    )


def get_latest_checkin(user_id):
    """查 user_id 最近一条签到（checkin_date desc）。（TMR-08）"""
    return TimerCheckin.query.filter_by(user_id=user_id).order_by(TimerCheckin.checkin_date.desc()).first()


def add_checkin(user_id, checkin_date, streak, total_days):
    """插入一条签到记录（streak/total_days 由 service 算好传入，不做 update）。（TMR-07）"""
    checkin = TimerCheckin(
        user_id=user_id,
        checkin_date=checkin_date,
        streak=streak,
        total_days=total_days,
    )
    db.session.add(checkin)
    return checkin


def count_completed(user_id, start, end, min_duration=None, subject_tag=None):
    """统计 completed 会话数：user_id + status=completed + end_at ∈ [start, end)，可选 duration >= min_duration、subject_tag 精确匹配。（TMR-08）"""
    query = TimerSession.query.filter(
        TimerSession.user_id == user_id,
        TimerSession.status == TimerStatus.COMPLETED,
        TimerSession.end_at >= start,
        TimerSession.end_at < end,
    )
    if min_duration is not None:
        query = query.filter(TimerSession.duration_sec >= min_duration)
    if subject_tag is not None:
        query = query.filter(TimerSession.subject_tag == subject_tag)
    return query.count()


def sum_completed_duration(user_id, start, end, subject_tag=None):
    """统计 completed 会话的 duration_sec 总和，空结果返回 0（非 None）；可选 subject_tag 精确匹配。（TMR-08）"""
    query = TimerSession.query.with_entities(
        func.coalesce(func.sum(TimerSession.duration_sec), 0)
    ).filter(
        TimerSession.user_id == user_id,
        TimerSession.status == TimerStatus.COMPLETED,
        TimerSession.end_at >= start,
        TimerSession.end_at < end,
    )
    if subject_tag is not None:
        query = query.filter(TimerSession.subject_tag == subject_tag)
    return int(query.scalar() or 0)


def count_checkins_between(user_id, start_date, end_date):
    """统计 checkin_date ∈ [start_date, end_date) 的签到天数。（TMR-08）"""
    return TimerCheckin.query.filter(
        TimerCheckin.user_id == user_id,
        TimerCheckin.checkin_date >= start_date,
        TimerCheckin.checkin_date < end_date,
    ).count()


def transition_session(user_id, session_id, expected_statuses, values) -> int:
    """原子状态迁移：仅当会话处于 expected_statuses 之一时按 values 更新；返回受影响行数（0 或 1）。

    bulk update 不触发 onupdate，updated_at 必须由调用方放进 values。
    """
    stmt = (
        update(TimerSession)
        .where(
            TimerSession.id == session_id,
            TimerSession.user_id == user_id,
            TimerSession.status.in_(expected_statuses),
        )
        .values(**values)
    )
    return db.session.execute(stmt, execution_options={"synchronize_session": False}).rowcount


def finalize_session(user_id, session_id, target_status, end_at, paused_sec, duration_sec, cutoff, updated_at):
    """原子结算：仅当会话仍 ongoing/paused 时置为 target_status 并写结算值；返回受影响行数（0 或 1）。

    bulk update 不触发 onupdate，updated_at 必须显式写；status.in_ 条件保证并发下只有一个调用方结算成功。
    仅 abort 写 interrupted=True；complete/settle 不碰 interrupted，保留库里原值（防覆盖 TMR-05 已上报的 true）。
    """
    values = {
        "status": target_status,
        "end_at": end_at,
        "paused_sec": paused_sec,
        "duration_sec": duration_sec,
        "cutoff_by_max_duration": cutoff,
        "paused_at": None,
        "updated_at": updated_at,
    }
    if target_status == TimerStatus.ABORTED:
        values["interrupted"] = True
    stmt = (
        update(TimerSession)
        .where(
            TimerSession.id == session_id,
            TimerSession.user_id == user_id,
            TimerSession.status.in_([TimerStatus.ONGOING, TimerStatus.PAUSED]),
        )
        .values(**values)
    )
    result = db.session.execute(stmt, execution_options={"synchronize_session": False})
    return result.rowcount


def increment_interrupt(user_id, session_id, count, updated_at):
    """原子累加 interrupt_count 并置 interrupted=True（仅 ongoing/paused）；返回受影响行数（0 或 1）。（TMR-05）"""
    stmt = (
        update(TimerSession)
        .where(
            TimerSession.id == session_id,
            TimerSession.user_id == user_id,
            TimerSession.status.in_([TimerStatus.ONGOING, TimerStatus.PAUSED]),
        )
        .values(
            interrupted=True,
            interrupt_count=TimerSession.interrupt_count + count,
            updated_at=updated_at,
        )
    )
    result = db.session.execute(stmt, execution_options={"synchronize_session": False})
    return result.rowcount
