"""timer 模块 ORM 模型。

仅实现 timer_session 单表,timer_checkin 暂缓。
"""

import enum
from datetime import datetime, timezone

from app.extensions import db


def _utcnow() -> datetime:
    """返回 UTC timezone-aware 当前时间。"""
    return datetime.now(timezone.utc)


class TimerMode(str, enum.Enum):
    """timer 会话模式（数据库存小写字符串值）。"""

    POMODORO = "pomodoro"
    FOCUS = "focus"
    COUNTDOWN = "countdown"
    # SHORT_BREAK = "short_break"  # 待 api.md 契约确认后再启用
    # LONG_BREAK = "long_break"    # 待 api.md 契约确认后再启用


class TimerStatus(str, enum.Enum):
    """timer 会话状态（数据库存小写字符串值）。"""

    ONGOING = "ongoing"
    PAUSED = "paused"
    COMPLETED = "completed"
    ABORTED = "aborted"


class TimerSession(db.Model):
    """timer_session 单表。"""

    __tablename__ = "timer_session"

    id = db.Column(db.BigInteger, primary_key=True, autoincrement=True)
    user_id = db.Column(db.BigInteger, index=True, nullable=False)

    mode = db.Column(
        db.Enum(TimerMode, values_callable=lambda e: [m.value for m in e], name="timer_session_mode"),
        nullable=False,
    )
    subject_tag = db.Column(db.String(32), nullable=True)

    status = db.Column(
        db.Enum(TimerStatus, values_callable=lambda e: [m.value for m in e], name="timer_session_status"),
        nullable=False,
    )

    start_at = db.Column(db.DateTime(timezone=True), nullable=False)
    end_at = db.Column(db.DateTime(timezone=True), nullable=True)
    target_end_at = db.Column(db.DateTime(timezone=True), nullable=True)
    paused_at = db.Column(db.DateTime(timezone=True), nullable=True)
    paused_sec = db.Column(db.Integer, nullable=False, default=0)
    duration_sec = db.Column(db.Integer, nullable=True)
    interrupted = db.Column(db.Boolean, nullable=False, default=False)
    interrupt_count = db.Column(db.Integer, nullable=False, default=0)

    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow)
