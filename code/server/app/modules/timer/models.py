"""timer 模块 ORM 模型。

实现 timer_session 与 timer_checkin 两表。
"""

import enum
from datetime import datetime, timezone

from sqlalchemy import DateTime, TypeDecorator
from sqlalchemy.dialects import mysql

from app.common.subjects import DEFAULT_SUBJECT_TAG
from app.extensions import db


def _utcnow() -> datetime:
    """返回 UTC timezone-aware 当前时间。"""
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator):
    """UTC 感知 DateTime：SQLite 不存时区，读出时补 UTC 时区。"""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def process_result_value(self, value, dialect):
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value


class EnumString(TypeDecorator):
    """VARCHAR(16) 存枚举 .value、读回还原成枚举成员；替代 db.Enum 让 DDL 渲染为 VARCHAR(16)。"""

    impl = db.String(16)
    cache_ok = True

    def __init__(self, enum_cls, *args, **kwargs):
        self.enum_cls = enum_cls
        super().__init__(*args, **kwargs)

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        return value.value if isinstance(value, enum.Enum) else str(value)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        try:
            return self.enum_cls(value)
        except ValueError:
            raise ValueError("未知的 %s 取值: %r" % (self.enum_cls.__name__, value))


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


class Subject(str, enum.Enum):
    """全站统一 9 科标准一级科目中除 DEFAULT_SUBJECT_TAG(未分类) 外的 8 个科目（V0.2 统一字典）。"""

    MATH = "数学"
    ENGLISH = "英语"
    POLITICS = "政治"
    MAJOR = "专业课"
    PHYSICS = "物理"
    CHEMISTRY = "化学"
    CODE = "编程"
    OTHER = "其他"


class TimerSession(db.Model):
    """timer_session 单表。"""

    __tablename__ = "timer_session"
    __table_args__ = (
        db.Index("idx_session_user_status", "user_id", "status"),
        db.Index("idx_session_user_start", "user_id", "start_at"),
        db.Index("idx_session_user_status_end", "user_id", "status", "end_at"),
    )

    # id/user_id：MySQL 下编译出 BIGINT UNSIGNED 与 schema 一致；SQLite 下退化为 INTEGER，保留 INTEGER PRIMARY KEY 的 rowid 自增
    id = db.Column(mysql.BIGINT(unsigned=True).with_variant(db.Integer, "sqlite"), primary_key=True, autoincrement=True)
    user_id = db.Column(mysql.BIGINT(unsigned=True).with_variant(db.Integer, "sqlite"), db.ForeignKey("user_account.id"), nullable=False)

    mode = db.Column(EnumString(TimerMode), nullable=False, default=TimerMode.POMODORO)
    planned_sec = db.Column(db.Integer, nullable=True)
    subject_tag = db.Column(db.String(32), nullable=False, default=DEFAULT_SUBJECT_TAG)

    status = db.Column(EnumString(TimerStatus), nullable=False, default=TimerStatus.ONGOING)

    start_at = db.Column(UTCDateTime(), nullable=False)
    end_at = db.Column(UTCDateTime(), nullable=True)
    target_end_at = db.Column(UTCDateTime(), nullable=True)
    paused_at = db.Column(UTCDateTime(), nullable=True)
    paused_sec = db.Column(db.Integer, nullable=False, default=0)
    duration_sec = db.Column(db.Integer, nullable=True)
    interrupted = db.Column(db.Boolean, nullable=False, default=False)
    cutoff_by_max_duration = db.Column(db.Boolean, nullable=False, default=False)
    interrupt_count = db.Column(db.Integer, nullable=False, default=0)

    created_at = db.Column(UTCDateTime(), nullable=False, default=_utcnow)
    updated_at = db.Column(UTCDateTime(), nullable=False, default=_utcnow, onupdate=_utcnow)


class TimerCheckin(db.Model):
    """timer_checkin 签到表。"""

    __tablename__ = "timer_checkin"
    __table_args__ = (db.UniqueConstraint("user_id", "checkin_date", name="uk_checkin_user_date"),)

    # id/user_id：MySQL 下编译出 BIGINT UNSIGNED 与 schema 一致；SQLite 下退化为 INTEGER，保留 INTEGER PRIMARY KEY 的 rowid 自增
    id = db.Column(mysql.BIGINT(unsigned=True).with_variant(db.Integer, "sqlite"), primary_key=True, autoincrement=True)
    user_id = db.Column(mysql.BIGINT(unsigned=True).with_variant(db.Integer, "sqlite"), db.ForeignKey("user_account.id"), nullable=False)
    checkin_date = db.Column(db.Date, nullable=False)
    streak = db.Column(db.Integer, nullable=False, default=1)
    total_days = db.Column(db.Integer, nullable=False, default=1)
    created_at = db.Column(UTCDateTime(), nullable=False, default=_utcnow)
    updated_at = db.Column(UTCDateTime(), nullable=False, default=_utcnow, onupdate=_utcnow)
