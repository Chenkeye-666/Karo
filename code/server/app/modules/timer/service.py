"""timer 服务层：TMR-01 会话生命周期 + TMR-07 完成结算 + TMR-08 查询/统计。

create_session / update_session / complete_session / abort_session / active_session / list_sessions / get_stats / get_month_stats 已实现；
report_interrupt 沿用 stub，待 TMR-05 迭代实现。
"""

from datetime import datetime, timedelta, time

from sqlalchemy import func

from app.common.errors import ApiError
from app.extensions import db
from app.modules.timer.models import (
    Subject,
    TimerCheckin,
    TimerMode,
    TimerSession,
    TimerStatus,
    DEFAULT_SUBJECT_TAG,
    _utcnow,
)

MAX_DURATION_SEC = 4 * 3600  # focus 模式结算阶段兜底上限（4 小时）


def create_session(user_id: int, payload: dict) -> TimerSession:
    """TMR-01：开始专注（返回裸 session，路由层直接 OutSchema.dump）。"""
    existing = TimerSession.query.filter(
        TimerSession.user_id == user_id,
        TimerSession.status.in_([TimerStatus.ONGOING, TimerStatus.PAUSED]),
    ).first()
    if existing is not None:
        raise ApiError("SESSION_ACTIVE", "已有进行中的计时会话", 409)

    mode = TimerMode(payload["mode"])
    raw_subject = payload.get("subject_tag")
    valid_subjects = {s.value for s in Subject}
    subject_tag = raw_subject if raw_subject in valid_subjects else DEFAULT_SUBJECT_TAG
    target_end_at = payload.get("target_end_at")

    session = TimerSession(
        user_id=user_id,
        mode=mode,
        subject_tag=subject_tag,
        status=TimerStatus.ONGOING,
        start_at=_utcnow(),
        target_end_at=target_end_at,
        paused_at=None,
        paused_sec=0,
        duration_sec=None,
        interrupted=False,
        interrupt_count=0,
    )
    db.session.add(session)
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return session


def update_session(user_id: int, session_id: int, payload: dict) -> tuple[TimerSession, datetime]:
    """TMR-01：暂停 / 继续 / 心跳（仅处理 action = pause/resume/heartbeat）。"""
    session = TimerSession.query.filter_by(id=session_id, user_id=user_id).first()
    if session is None:
        raise ApiError("SESSION_NOT_FOUND", "会话不存在或不属于当前用户", 404)

    action = payload["action"]
    now = _utcnow()

    if action == "pause":
        if session.status != TimerStatus.ONGOING:
            raise ApiError("SESSION_STATE_INVALID", "当前会话状态不支持该操作", 409)
        session.status = TimerStatus.PAUSED
        session.paused_at = now
    elif action == "resume":
        if session.status != TimerStatus.PAUSED:
            raise ApiError("SESSION_STATE_INVALID", "当前会话状态不支持该操作", 409)
        session.paused_sec += int((now - session.paused_at).total_seconds())
        session.paused_at = None
        session.status = TimerStatus.ONGOING
    elif action == "heartbeat":
        # 手动赋值使 updated_at 变脏以触发 UPDATE（模型 onupdate 会覆盖为最新 UTC，语义一致）
        session.updated_at = now
        # 状态非法判定本期放宽，后续迭代再补

    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return session, now


def complete_session(user_id: int, session_id: int, payload: dict, client_tz) -> tuple[TimerSession, datetime]:
    """TMR-07：完成专注（结算 + 签到；payload 保留但本期不读取）。"""
    session = TimerSession.query.filter_by(id=session_id, user_id=user_id).first()
    if session is None:
        raise ApiError("SESSION_NOT_FOUND", "会话不存在或不属于当前用户", 404)

    if session.status == TimerStatus.COMPLETED:
        return session, _utcnow()

    if session.status not in (TimerStatus.ONGOING, TimerStatus.PAUSED):
        raise ApiError("SESSION_STATE_INVALID", "当前会话状态不支持该操作", 409)

    now = _utcnow()
    if session.status == TimerStatus.PAUSED and session.paused_at is not None:
        session.paused_sec += int((now - session.paused_at).total_seconds())
    session.end_at = now
    raw = int((now - session.start_at).total_seconds()) - session.paused_sec
    # focus 模式结算阶段兜底截断（非创建期拦截）；countdown 上限 12h 不在此兜底范围
    if session.mode == TimerMode.FOCUS and raw > MAX_DURATION_SEC:
        session.duration_sec = MAX_DURATION_SEC
        # TODO: 对照 PRD 与 TMR-05 中断口径，确认 complete 超时置 interrupted 的语义
        session.interrupted = True
    else:
        session.duration_sec = raw
    session.status = TimerStatus.COMPLETED
    session.paused_at = None

    # 签到：仅本次刚结算为 completed 且有效时长 >= 60 秒
    if session.duration_sec >= 60:
        checkin_date = session.end_at.astimezone(client_tz).date()
        existing = TimerCheckin.query.filter_by(user_id=user_id, checkin_date=checkin_date).first()
        if existing is None:
            prev = TimerCheckin.query.filter_by(
                user_id=user_id, checkin_date=checkin_date - timedelta(days=1)
            ).first()
            streak = prev.streak + 1 if prev else 1
            total_days = TimerCheckin.query.filter_by(user_id=user_id).count() + 1
            db.session.add(TimerCheckin(
                user_id=user_id,
                checkin_date=checkin_date,
                streak=streak,
                total_days=total_days,
            ))

    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return session, now


def abort_session(user_id: int, session_id: int, payload: dict) -> tuple[TimerSession, datetime]:
    """TMR-01：放弃本次专注（payload 保留但本期不读取）。"""
    session = TimerSession.query.filter_by(id=session_id, user_id=user_id).first()
    if session is None:
        raise ApiError("SESSION_NOT_FOUND", "会话不存在或不属于当前用户", 404)

    if session.status not in (TimerStatus.ONGOING, TimerStatus.PAUSED):
        raise ApiError("SESSION_STATE_INVALID", "当前会话状态不支持该操作", 409)

    now = _utcnow()
    if session.status == TimerStatus.PAUSED and session.paused_at is not None:
        session.paused_sec += int((now - session.paused_at).total_seconds())
    session.end_at = now
    raw = int((now - session.start_at).total_seconds()) - session.paused_sec
    # focus 模式结算阶段兜底截断（非创建期拦截）；countdown 上限 12h 不在此兜底范围
    session.duration_sec = MAX_DURATION_SEC if session.mode == TimerMode.FOCUS and raw > MAX_DURATION_SEC else raw
    session.interrupted = True  # 放弃语义，保持不变
    # 不修改 interrupt_count（计数由独立 interrupt 上报接口累加）
    session.status = TimerStatus.ABORTED
    session.paused_at = None

    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return session, now

def active_session(user_id):
    """TMR-08：进行中会话（重启恢复）。

    按 user_id 查 status ∈ {ongoing, paused} 的最新会话，没有则返回 None。
    """
    return (
        TimerSession.query.filter(
            TimerSession.user_id == user_id,
            TimerSession.status.in_([TimerStatus.ONGOING, TimerStatus.PAUSED]),
        )
        .order_by(TimerSession.id.desc())
        .first()
    )

def list_sessions(user_id, limit, subject_tag):
    """TMR-08：专注历史（completed/aborted，按 id 倒序，limit 限制条数）。"""
    query = TimerSession.query.filter(
        TimerSession.user_id == user_id,
        TimerSession.status.in_([TimerStatus.COMPLETED, TimerStatus.ABORTED]),
    )
    if subject_tag is not None:
        query = query.filter(TimerSession.subject_tag == subject_tag)
    total = query.count()
    items = query.order_by(TimerSession.id.desc()).limit(limit).all()
    return items, total

def get_stats(user_id, params, client_tz):
    """TMR-08：今日 / 本周统计（range 只校验，固定同时返回今日与本周）。"""
    now = _utcnow()
    today_local = now.astimezone(client_tz).date()
    yesterday = today_local - timedelta(days=1)

    today_start = datetime.combine(today_local, time.min, tzinfo=client_tz)
    today_end = datetime.combine(today_local + timedelta(days=1), time.min, tzinfo=client_tz)

    monday = today_local - timedelta(days=today_local.weekday())
    week_start = datetime.combine(monday, time.min, tzinfo=client_tz)
    week_end = datetime.combine(monday + timedelta(days=7), time.min, tzinfo=client_tz)

    def _completed_in(start, end):
        return TimerSession.query.filter(
            TimerSession.user_id == user_id,
            TimerSession.status == TimerStatus.COMPLETED,
            TimerSession.end_at >= start,
            TimerSession.end_at < end,
        )

    today_duration_sec = _completed_in(today_start, today_end).with_entities(
        func.coalesce(func.sum(TimerSession.duration_sec), 0)
    ).scalar() or 0
    session_count = _completed_in(today_start, today_end).count()
    valid_session_count = _completed_in(today_start, today_end).filter(
        TimerSession.duration_sec >= 60
    ).count()
    week_duration_sec = _completed_in(week_start, week_end).with_entities(
        func.coalesce(func.sum(TimerSession.duration_sec), 0)
    ).scalar() or 0

    latest = TimerCheckin.query.filter_by(user_id=user_id).order_by(TimerCheckin.checkin_date.desc()).first()
    streak = latest.streak if latest is not None and latest.checkin_date in (today_local, yesterday) else 0
    total_checkin_days = latest.total_days if latest is not None else 0

    return {
        "today_duration_sec": int(today_duration_sec),
        "session_count": session_count,
        "valid_session_count": valid_session_count,
        "week_duration_sec": int(week_duration_sec),
        "streak": streak,
        "total_checkin_days": total_checkin_days,
    }

def report_interrupt(user_id, session_id, payload):
    """TMR-05：中断上报。

    实现步骤：
    1. 按 user_id + id 查进行中会话，否则 409。
    2. 累加 interrupt_count 并置 interrupted=true；同秒重复上报去抖。
    """
    raise NotImplementedError("timer.report_interrupt 待实现（TMR-05）")

def get_month_stats(user_id, params, client_tz):
    """TMR-08：月度统计（month=YYYY-MM 可选，缺省用当前客户端时区月）。"""
    month = params.get("month")
    if month:
        parsed = datetime.strptime(month, "%Y-%m")
        year, mon = parsed.year, parsed.month
    else:
        local_now = _utcnow().astimezone(client_tz)
        year, mon = local_now.year, local_now.month

    start = datetime(year, mon, 1, tzinfo=client_tz)
    if mon == 12:
        next_year, next_mon = year + 1, 1
    else:
        next_year, next_mon = year, mon + 1
    end = datetime(next_year, next_mon, 1, tzinfo=client_tz)

    query = TimerSession.query.filter(
        TimerSession.user_id == user_id,
        TimerSession.status == TimerStatus.COMPLETED,
        TimerSession.end_at >= start,
        TimerSession.end_at < end,
    )
    month_duration_sec = int(query.with_entities(func.coalesce(func.sum(TimerSession.duration_sec), 0)).scalar() or 0)
    session_count = query.count()
    valid_session_count = query.filter(TimerSession.duration_sec >= 60).count()
    month_checkin_days = TimerCheckin.query.filter(
        TimerCheckin.user_id == user_id,
        TimerCheckin.checkin_date >= start.date(),
        TimerCheckin.checkin_date < end.date(),
    ).count()

    return {
        "month_duration_sec": month_duration_sec,
        "session_count": session_count,
        "valid_session_count": valid_session_count,
        "month_checkin_days": month_checkin_days,
    }
