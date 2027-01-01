"""timer 服务层：TMR-01 会话生命周期 + TMR-05 中断上报 + TMR-07 完成结算 + TMR-08 查询/统计。

9 个公开入口：create / update / complete / abort / active / list / get_stats / report_interrupt / get_month_stats。
"""

import logging
from datetime import datetime, timedelta, time

from sqlalchemy.exc import IntegrityError, OperationalError

from app.common.errors import ApiError
from app.common.subjects import normalize_subject_filter, normalize_subject_tag
from app.extensions import db
from app.modules.account.service import ensure_active_user
from app.modules.timer import repository as repo
from app.modules.timer.models import (
    TimerMode,
    TimerSession,
    TimerStatus,
    _utcnow,
)

MAX_DURATION_SEC = 4 * 3600  # focus 模式单次专注 4 小时封顶上限
MYSQL_DEADLOCK_ERRNO = 1213

logger = logging.getLogger(__name__)


def _is_mysql_deadlock(exc) -> bool:
    """MySQL 1213：并发插入撞插入意向锁；其余 OperationalError 原样上抛，不掩盖真故障。"""
    args = getattr(getattr(exc, "orig", None), "args", ()) or ()
    return bool(args) and args[0] == MYSQL_DEADLOCK_ERRNO


def _apply_duration_cap(mode, raw):
    """focus 模式 4h 封顶：返回 (duration_sec, cutoff)；raw < 0 按 0（时钟回拨防御）。

    番茄刻意不设硬上限：超过 120 分钟只做「建议休息」提示，不截断、不拒绝签到，属产品有意决策。
    """
    raw = max(int(raw), 0)
    if mode == TimerMode.FOCUS and raw > MAX_DURATION_SEC:
        return MAX_DURATION_SEC, True
    return raw, False


def elapsed_sec(session):
    """纯计算会话已进行秒数（不查库），小于 0 返回 0。"""
    if session.status in (TimerStatus.COMPLETED, TimerStatus.ABORTED):
        result = session.duration_sec or 0
    elif session.status == TimerStatus.ONGOING:
        result = int((_utcnow() - session.start_at).total_seconds()) - session.paused_sec
    else:  # PAUSED
        if session.paused_at is None:
            return 0
        result = int((session.paused_at - session.start_at).total_seconds()) - session.paused_sec
    return max(result, 0)


def create_session(user_id: int, payload: dict, client_tz) -> TimerSession:
    """TMR-01：开始专注（返回裸 session，路由层直接 OutSchema.dump）。"""
    now = _utcnow()
    ensure_active_user(user_id)
    settle_expired(user_id, client_tz)
    rows = repo.lock_active_sessions(user_id)
    if rows:
        db.session.rollback()                     # 释放 lock_active_sessions 拿到的记录锁
        raise ApiError("SESSION_ACTIVE", "已有进行中的计时会话", 409)

    mode = TimerMode(payload["mode"])
    subject_tag = normalize_subject_tag(payload.get("subject_tag"))
    target_end_at = payload.get("target_end_at")
    planned_sec = payload.get("planned_sec")

    session = repo.create_timer_session(
        user_id, mode, subject_tag, now, target_end_at, planned_sec
    )
    try:
        db.session.commit()
    except OperationalError as exc:
        db.session.rollback()
        if _is_mysql_deadlock(exc):
            locked = bool(repo.lock_active_sessions(user_id))
            db.session.rollback()
            if locked:
                raise ApiError("SESSION_ACTIVE", "已有进行中的计时会话", 409) from None
        raise
    except Exception:
        db.session.rollback()
        raise
    return session


def update_session(user_id: int, session_id: int, payload: dict, client_tz) -> tuple[TimerSession, datetime]:
    """TMR-01：暂停 / 继续 / 心跳（仅处理 action = pause/resume/heartbeat）。"""
    now = _utcnow()
    ensure_active_user(user_id)
    settle_expired(user_id, client_tz)
    session = repo.get_timer_session(user_id, session_id)
    if session is None:
        db.session.rollback()
        raise ApiError("NOT_FOUND", "会话不存在或不属于当前用户", 404)

    action = payload["action"]

    if action == "pause":
        if session.status != TimerStatus.ONGOING:
            db.session.rollback()
            raise ApiError("SESSION_STATE_INVALID", "当前会话状态不支持该操作", 409)
        rc = repo.transition_session(user_id, session_id, (TimerStatus.ONGOING,),
                                     {"status": TimerStatus.PAUSED, "paused_at": now, "updated_at": now})
        if rc != 1:
            db.session.rollback()
            again = repo.get_timer_session(user_id, session_id)
            if again is None:
                raise ApiError("NOT_FOUND", "会话不存在或不属于当前用户", 404)
            raise ApiError("SESSION_STATE_INVALID", "当前会话状态不支持该操作", 409)
        db.session.commit()
        db.session.refresh(session)
    elif action == "resume":
        if session.status != TimerStatus.PAUSED:
            db.session.rollback()
            raise ApiError("SESSION_STATE_INVALID", "当前会话状态不支持该操作", 409)
        if session.paused_at is None:
            db.session.rollback()
            raise ApiError("SESSION_STATE_INVALID", "会话状态异常，请重新开始", 409)
        paused_end = now
        if session.mode == TimerMode.COUNTDOWN and session.target_end_at is not None and now > session.target_end_at:
            # 会话在 target 就该结束，target 之后的暂停不计入"未学习时长"
            paused_end = max(session.paused_at, session.target_end_at)
        new_paused_sec = session.paused_sec + max(int((paused_end - session.paused_at).total_seconds()), 0)
        rc = repo.transition_session(user_id, session_id, (TimerStatus.PAUSED,),
                                     {"status": TimerStatus.ONGOING, "paused_sec": new_paused_sec,
                                      "paused_at": None, "updated_at": now})
        if rc != 1:
            db.session.rollback()
            again = repo.get_timer_session(user_id, session_id)
            if again is None:
                raise ApiError("NOT_FOUND", "会话不存在或不属于当前用户", 404)
            raise ApiError("SESSION_STATE_INVALID", "当前会话状态不支持该操作", 409)
        db.session.commit()
        db.session.refresh(session)
    elif action == "heartbeat":
        if session.status not in (TimerStatus.ONGOING, TimerStatus.PAUSED):
            db.session.rollback()
            raise ApiError("SESSION_STATE_INVALID", "当前会话状态不支持该操作", 409)
        rc = repo.transition_session(user_id, session_id,
                                     (TimerStatus.ONGOING, TimerStatus.PAUSED), {"updated_at": now})
        if rc != 1:
            db.session.rollback()
            again = repo.get_timer_session(user_id, session_id)
            if again is None:
                raise ApiError("NOT_FOUND", "会话不存在或不属于当前用户", 404)
            raise ApiError("SESSION_STATE_INVALID", "当前会话状态不支持该操作", 409)
        db.session.commit()
        db.session.refresh(session)

    # countdown 到点懒结算：三个分支结束后、return 前执行一次（复用函数开头的 now）
    if session.mode == TimerMode.COUNTDOWN and session.target_end_at is not None and session.target_end_at <= now:
        settle_expired(user_id, client_tz)

    return session, now


def _maybe_checkin(session, end_at, client_tz):
    """有效时长 >= 60 时签到（savepoint 隔离，唯一约束兜底），返回 checkin_info 或 None。"""
    if session.duration_sec is None or session.duration_sec < 60:
        return None
    checkin_date = end_at.astimezone(client_tz).date()
    latest = repo.get_latest_checkin(session.user_id)
    if latest is not None and checkin_date < latest.checkin_date:
        # 客户端切时区导致本地日期倒退：拒绝补签更早日期，避免 total_checkin_days 虚增
        return None
    try:
        with db.session.begin_nested():
            if repo.get_checkin(session.user_id, checkin_date) is not None:
                return None
            prev = repo.get_prev_checkin(session.user_id, checkin_date - timedelta(days=1))
            streak = prev.streak + 1 if prev else 1
            total_days = repo.count_checkins(session.user_id) + 1
            repo.add_checkin(session.user_id, checkin_date, streak, total_days)
            db.session.flush()
        return {"checkin_date": checkin_date, "streak": streak, "total_days": total_days}
    except IntegrityError:
        # 并发已签：唯一约束兜底，视为已签，不重复
        return None


def complete_session(user_id: int, session_id: int, payload: dict, client_tz) -> tuple[TimerSession, datetime, dict]:
    """TMR-07：完成专注（原子结算 + 签到；返回 (session, server_time, checkin_info)）。"""
    now = _utcnow()
    ensure_active_user(user_id)
    session = repo.get_timer_session(user_id, session_id)
    if session is None:
        db.session.rollback()
        raise ApiError("NOT_FOUND", "会话不存在或不属于当前用户", 404)

    if session.status == TimerStatus.COMPLETED:
        db.session.rollback()
        session = repo.get_timer_session(user_id, session_id)     # 重读，保证 dump 的是库里的 completed
        return session, now, None

    if session.status not in (TimerStatus.ONGOING, TimerStatus.PAUSED):
        db.session.rollback()
        raise ApiError("SESSION_STATE_INVALID", "当前会话状态不支持该操作", 409)

    end_at = now
    if session.mode == TimerMode.COUNTDOWN and session.target_end_at and session.target_end_at <= now:
        end_at = session.target_end_at                       # 结算点固定为到点时间
    paused_sec = session.paused_sec
    if session.status == TimerStatus.PAUSED and session.paused_at is not None:
        paused_sec += max(int((min(now, end_at) - session.paused_at).total_seconds()), 0)
    raw = int((end_at - session.start_at).total_seconds()) - paused_sec
    duration_sec, cutoff = _apply_duration_cap(session.mode, raw)

    rowcount = repo.finalize_session(
        user_id, session_id, TimerStatus.COMPLETED, end_at, paused_sec, duration_sec, cutoff, now
    )
    if rowcount == 1:
        db.session.refresh(session)
        checkin_info = _maybe_checkin(session, end_at, client_tz)
        from app.modules.los import service as los_service
        try:
            los_service.record_event(
                user_id,
                event_name="timer.completed",
                event_id=str(session.id),
                source_module="timer",
                payload={
                    "duration_sec": int(duration_sec),
                    "interrupted": bool(session.interrupt_count > 0),
                    "subject_tag": session.subject_tag,
                },
                occurred_at=end_at,
            )
        except Exception:
            logger.warning("los auto-instrument failed: %s", "timer.completed", exc_info=True)
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            raise
        return session, now, checkin_info

    db.session.rollback()
    session = repo.get_timer_session(user_id, session_id)
    if session is None:
        raise ApiError("NOT_FOUND", "会话不存在或不属于当前用户", 404)
    if session.status == TimerStatus.COMPLETED:
        return session, now, None
    raise ApiError("SESSION_STATE_INVALID", "当前会话状态不支持该操作", 409)


def settle_expired(user_id, client_tz):
    """countdown 到点懒结算：查一条已过点的 ongoing countdown，原子结算；无则 None。（TMR-03）"""
    now = _utcnow()
    session = repo.get_expired_countdown(user_id, now)
    if session is None:
        return None

    end_at = session.target_end_at
    paused_sec = session.paused_sec
    raw = int((end_at - session.start_at).total_seconds()) - paused_sec
    duration_sec, cutoff = _apply_duration_cap(session.mode, raw)

    rowcount = repo.finalize_session(
        user_id, session.id, TimerStatus.COMPLETED, end_at, paused_sec, duration_sec, cutoff, now
    )
    if rowcount == 1:
        db.session.refresh(session)
        _maybe_checkin(session, end_at, client_tz)
        from app.modules.los import service as los_service
        try:
            los_service.record_event(
                user_id,
                event_name="timer.completed",
                event_id=str(session.id),
                source_module="timer",
                payload={
                    "duration_sec": int(duration_sec),
                    "interrupted": bool(session.interrupt_count > 0),
                    "subject_tag": session.subject_tag,
                },
                occurred_at=end_at,
            )
        except Exception:
            logger.warning("los auto-instrument failed: %s", "timer.completed", exc_info=True)
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            raise
        return session

    db.session.rollback()
    return None


def abort_session(user_id: int, session_id: int, payload: dict, client_tz) -> tuple[TimerSession, datetime]:
    """TMR-01：放弃本次专注（payload 保留但本期不读取）。"""
    now = _utcnow()
    ensure_active_user(user_id)
    # 已到点 countdown 先收敛为 completed，随后状态守卫返 409
    settle_expired(user_id, client_tz)
    session = repo.get_timer_session(user_id, session_id)
    if session is None:
        db.session.rollback()
        raise ApiError("NOT_FOUND", "会话不存在或不属于当前用户", 404)

    if session.status not in (TimerStatus.ONGOING, TimerStatus.PAUSED):
        db.session.rollback()
        raise ApiError("SESSION_STATE_INVALID", "当前会话状态不支持该操作", 409)

    end_at = now
    if session.mode == TimerMode.COUNTDOWN and session.target_end_at and session.target_end_at <= now:
        end_at = session.target_end_at                       # 结算点固定为到点时间
    paused_sec = session.paused_sec
    if session.status == TimerStatus.PAUSED and session.paused_at is not None:
        paused_sec += max(int((min(now, end_at) - session.paused_at).total_seconds()), 0)
    raw = int((end_at - session.start_at).total_seconds()) - paused_sec
    duration_sec, cutoff = _apply_duration_cap(session.mode, raw)
    # 放弃记录 interrupted（对齐规格书 TMR-02）；interrupt_count 不在这里改，由独立 interrupt 接口累加

    rowcount = repo.finalize_session(
        user_id, session_id, TimerStatus.ABORTED, end_at, paused_sec, duration_sec, cutoff, now
    )
    if rowcount == 1:
        db.session.refresh(session)
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            raise
        return session, now

    db.session.rollback()
    # rowcount==0：并发下已被 complete/abort，状态已不是 ongoing/paused，不能放弃已结束会话
    raise ApiError("SESSION_STATE_INVALID", "当前会话状态不支持该操作", 409)


def active_session(user_id, client_tz):
    """TMR-08：进行中会话（重启恢复）。"""
    ensure_active_user(user_id)
    settle_expired(user_id, client_tz)
    return repo.get_active_timer_session(user_id)


def list_sessions(user_id, limit, subject_tag, client_tz):
    """TMR-08：专注历史（completed/aborted，按 id 倒序，limit 限制条数）。"""
    ensure_active_user(user_id)
    settle_expired(user_id, client_tz)
    return repo.list_timer_sessions(user_id, limit, normalize_subject_filter(subject_tag))


def get_stats(user_id, params, client_tz):
    """TMR-08：今日 / 本周统计。

    range 只影响「计数」口径：range=today（默认）session_count/valid_session_count 按今日区间，
    range=week 按本周区间；today_duration_sec 恒为今日、week_duration_sec 恒为本周；
    streak 按本地日期取当日/昨日签到（跨时区不清零、不虚增），total_checkin_days 为签到总条数，均不受 range 影响。
    可选 subject_tag 精确筛选。
    """
    ensure_active_user(user_id)
    settle_expired(user_id, client_tz)
    subject = normalize_subject_filter(params.get("subject_tag"))
    range_ = params.get("range", "today")
    now = _utcnow()
    today_local = now.astimezone(client_tz).date()
    yesterday = today_local - timedelta(days=1)

    today_start = datetime.combine(today_local, time.min, tzinfo=client_tz)
    today_end = datetime.combine(today_local + timedelta(days=1), time.min, tzinfo=client_tz)

    monday = today_local - timedelta(days=today_local.weekday())
    week_start = datetime.combine(monday, time.min, tzinfo=client_tz)
    week_end = datetime.combine(monday + timedelta(days=7), time.min, tzinfo=client_tz)

    today_duration_sec = repo.sum_completed_duration(user_id, today_start, today_end, subject_tag=subject)
    week_duration_sec = repo.sum_completed_duration(user_id, week_start, week_end, subject_tag=subject)

    # range 只切换计数区间（today 默认，week 按本周）
    count_start, count_end = (week_start, week_end) if range_ == "week" else (today_start, today_end)
    session_count = repo.count_completed(user_id, count_start, count_end, subject_tag=subject)
    valid_session_count = repo.count_completed(user_id, count_start, count_end, min_duration=60, subject_tag=subject)

    total_checkin_days = repo.count_checkins(user_id)
    today_rec = repo.get_checkin(user_id, today_local)
    if today_rec:
        streak = today_rec.streak
    else:
        y_rec = repo.get_checkin(user_id, yesterday)
        streak = y_rec.streak if y_rec else 0

    return {
        "today_duration_sec": today_duration_sec,
        "session_count": session_count,
        "valid_session_count": valid_session_count,
        "week_duration_sec": week_duration_sec,
        "streak": streak,
        "total_checkin_days": total_checkin_days,
    }


def report_interrupt(user_id, session_id, payload, client_tz):
    """TMR-05：中断上报。累加 interrupt_count（count 由前端传）、置 interrupted=true；
    不改会话状态、不结算、不写 end_at/duration_sec；仅 ongoing/paused 可上报。"""
    ensure_active_user(user_id)
    settle_expired(user_id, client_tz)
    session = repo.get_timer_session(user_id, session_id)
    if session is None:
        db.session.rollback()
        raise ApiError("NOT_FOUND", "会话不存在或不属于当前用户", 404)

    if session.status not in (TimerStatus.ONGOING, TimerStatus.PAUSED):
        db.session.rollback()
        raise ApiError("SESSION_STATE_INVALID", "当前会话状态不支持该操作", 409)

    count = payload["count"]
    now = _utcnow()
    rowcount = repo.increment_interrupt(user_id, session_id, count, now)
    if rowcount != 1:
        db.session.rollback()
        raise ApiError("SESSION_STATE_INVALID", "当前会话状态不支持该操作", 409)

    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    db.session.refresh(session)
    return session


def get_month_stats(user_id, params, client_tz):
    """TMR-08：月度统计（month=YYYY-MM 可选，缺省用当前客户端时区月；可选 subject_tag 精确筛选）。"""
    ensure_active_user(user_id)
    settle_expired(user_id, client_tz)
    month = params.get("month")
    subject = normalize_subject_filter(params.get("subject_tag"))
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

    month_duration_sec = repo.sum_completed_duration(user_id, start, end, subject_tag=subject)
    session_count = repo.count_completed(user_id, start, end, subject_tag=subject)
    valid_session_count = repo.count_completed(user_id, start, end, min_duration=60, subject_tag=subject)
    month_checkin_days = repo.count_checkins_between(user_id, start.date(), end.date())

    return {
        "month_duration_sec": month_duration_sec,
        "session_count": session_count,
        "valid_session_count": valid_session_count,
        "month_checkin_days": month_checkin_days,
    }


def get_readonly_focus_stats(user_id):
    """只读指标（PLS-06/07 跨模块取数）：累计签到天数 + 历史最高连签。

    不鉴权、不调 settle_expired、不 commit/rollback、不写库；鉴权由调用方（palace）统一做。
    """
    return {
        "total_checkin_days": repo.count_checkins(user_id),
        "max_streak": repo.max_streak(user_id),
    }


def _dump_checkin(c):
    """签到记录导出序列化（id/checkin_date/streak/total_days/created_at/updated_at）。"""
    from app.common.response import iso_utc

    return {
        "id": c.id,
        "checkin_date": c.checkin_date.isoformat() if c.checkin_date else None,
        "streak": c.streak,
        "total_days": c.total_days,
        "created_at": iso_utc(c.created_at),
        "updated_at": iso_utc(c.updated_at),
    }


def export_user_data(user_id):
    """ACC-08 只读导出钩子：sessions + checkins + truncated；零写副作用（不调 settle_expired / 不鉴权 / 不写库）。"""
    from app.modules.timer.schemas import SessionOutSchema

    sessions, session_total = repo.list_timer_sessions(user_id, limit=500, subject_tag=None)
    checkins, checkin_total = repo.list_checkins(user_id, limit=500)
    truncated = session_total > len(sessions) or checkin_total > len(checkins)
    return {
        "sessions": [SessionOutSchema().dump(s) for s in sessions],
        "checkins": [_dump_checkin(c) for c in checkins],
        "truncated": bool(truncated),
    }
