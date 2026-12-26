"""solve 模块 ORM 模型：solve_session 与 wrong_question（DDL 以 schema.sql 为准）。"""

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


BIGINT_ID = mysql.BIGINT(unsigned=True).with_variant(db.Integer, "sqlite")

SOURCE_PHOTO = "photo"
SOURCE_MANUAL = "manual"
STATUS_SOLVING = "solving"
STATUS_SOLVED = "solved"
STATUS_FAILED = "failed"
STATUS_HINTING = "hinting"
REVIEW_STATUS_NEW = "new"
REVIEW_STATUS_REVIEWED = "reviewed"
REVIEW_STATUS_MASTERED = "mastered"


class SolveSession(db.Model):
    """解题会话。"""

    __tablename__ = "solve_session"
    __table_args__ = (
        db.Index("idx_solve_user_time", "user_id", "created_at"),
    )

    id = db.Column(BIGINT_ID, primary_key=True, autoincrement=True)
    user_id = db.Column(BIGINT_ID, db.ForeignKey("user_account.id"), nullable=False)
    subject_tag = db.Column(db.String(32), nullable=False, default=DEFAULT_SUBJECT_TAG)
    source = db.Column(db.String(16), nullable=False, default=SOURCE_MANUAL)
    question_text = db.Column(db.Text, nullable=False)
    image_url = db.Column(db.String(255), nullable=False, default="")
    solution_steps = db.Column(db.JSON, nullable=True)
    final_answer = db.Column(db.Text, nullable=True)
    knowledge_tags = db.Column(db.JSON, nullable=True)
    needs_review = db.Column(db.Boolean, nullable=False, default=False)
    model = db.Column(db.String(64), nullable=False, default="")
    status = db.Column(db.String(16), nullable=False, default=STATUS_SOLVING)
    hints = db.Column(db.JSON, nullable=True)
    created_at = db.Column(UTCDateTime(), nullable=False, default=_utcnow)
    updated_at = db.Column(UTCDateTime(), nullable=False, default=_utcnow, onupdate=_utcnow)


class WrongQuestion(db.Model):
    """错题本。"""

    __tablename__ = "wrong_question"
    __table_args__ = (
        db.UniqueConstraint("user_id", "question_hash", name="uk_wrong_user_hash"),
        db.Index("idx_wrong_user_status", "user_id", "review_status"),
        db.Index("idx_wrong_user_subject", "user_id", "subject_tag"),
    )

    id = db.Column(BIGINT_ID, primary_key=True, autoincrement=True)
    user_id = db.Column(BIGINT_ID, db.ForeignKey("user_account.id"), nullable=False)
    session_id = db.Column(BIGINT_ID, db.ForeignKey("solve_session.id", ondelete="SET NULL"), nullable=True)
    subject_tag = db.Column(db.String(32), nullable=False, default=DEFAULT_SUBJECT_TAG)
    question_text = db.Column(db.Text, nullable=False)
    question_hash = db.Column(db.String(64), nullable=False, default="")
    answer = db.Column(db.Text, nullable=True)
    knowledge_tags = db.Column(db.JSON, nullable=True)
    wrong_reason = db.Column(db.String(500), nullable=False, default="")
    review_status = db.Column(db.String(16), nullable=False, default=REVIEW_STATUS_NEW)
    reviewed_at = db.Column(UTCDateTime(), nullable=True)
    created_at = db.Column(UTCDateTime(), nullable=False, default=_utcnow)
    updated_at = db.Column(UTCDateTime(), nullable=False, default=_utcnow, onupdate=_utcnow)


class SolveOcrRecord(db.Model):
    """拍照识题缓存记录（SLV-01）：同用户同图命中缓存，不重复识图/扣额度。"""

    __tablename__ = "solve_ocr_record"
    __table_args__ = (
        db.UniqueConstraint("user_id", "image_hash", name="uk_ocr_user_hash"),
        db.Index("idx_ocr_user_time", "user_id", "created_at"),
    )

    id = db.Column(BIGINT_ID, primary_key=True, autoincrement=True)
    user_id = db.Column(BIGINT_ID, db.ForeignKey("user_account.id"), nullable=False)
    image_hash = db.Column(db.String(64), nullable=False)
    image_url = db.Column(db.String(255), nullable=False, default="")
    question_text = db.Column(db.Text, nullable=False)
    uncertain_segments = db.Column(db.JSON, nullable=True)
    created_at = db.Column(UTCDateTime(), nullable=False, default=_utcnow)
