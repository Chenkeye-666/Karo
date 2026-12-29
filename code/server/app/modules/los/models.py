"""los 数据模型：严格对齐 server/schema.sql（MySQL 8 / SQLite 双兼容）。"""

from datetime import datetime, timezone

from sqlalchemy.dialects import mysql

from app.common.response import iso_utc
from app.extensions import db

BIGINT_ID = mysql.BIGINT(unsigned=True).with_variant(db.Integer, "sqlite")


def utcnow_naive():
    """返回 UTC naive datetime，对应 schema.sql 的 DATETIME(3) 约定。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class LosEvent(db.Model):
    """LOS-01：轻量同库学习事件日志，按 (user_id, event_name, event_id) 唯一幂等去重。"""

    __tablename__ = "los_event"
    __table_args__ = (
        db.UniqueConstraint("user_id", "event_name", "event_id", name="uk_los_event_dedup"),
        db.Index("idx_los_event_user_time", "user_id", "occurred_at"),
    )

    id = db.Column(BIGINT_ID, primary_key=True, autoincrement=True)
    user_id = db.Column(BIGINT_ID, db.ForeignKey("user_account.id"), nullable=False)
    event_name = db.Column(db.String(64), nullable=False)
    event_id = db.Column(db.String(64), nullable=False)
    source_module = db.Column(db.String(16), nullable=False)
    schema_version = db.Column(db.String(16), nullable=False, default="v1")
    payload = db.Column(db.JSON, nullable=True)
    occurred_at = db.Column(db.DateTime, nullable=False, default=utcnow_naive)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow_naive)

    def to_dict(self):
        return {
            "id": self.id,
            "event_name": self.event_name,
            "event_id": self.event_id,
            "source_module": self.source_module,
            "schema_version": self.schema_version,
            "payload": dict(self.payload or {}) if isinstance(self.payload, dict) else {},
            "occurred_at": iso_utc(self.occurred_at),
            "created_at": iso_utc(self.created_at),
        }


class LosProfile(db.Model):
    """LOS-02：统一学情画像投影（只读聚合各维度，支持基于 los_event 全量重放重建，严禁反向写业务表）。"""

    __tablename__ = "los_profile"
    __table_args__ = (db.UniqueConstraint("user_id", name="uk_los_profile_user"),)

    id = db.Column(BIGINT_ID, primary_key=True, autoincrement=True)
    user_id = db.Column(BIGINT_ID, db.ForeignKey("user_account.id"), nullable=False)
    focus_summary = db.Column(db.JSON, nullable=True)
    weakness_summary = db.Column(db.JSON, nullable=True)
    emotion_summary = db.Column(db.JSON, nullable=True)
    review_summary = db.Column(db.JSON, nullable=True)
    last_event_id = db.Column(BIGINT_ID, nullable=True)
    rebuilt_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow_naive)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow_naive, onupdate=utcnow_naive)

    def to_dict(self):
        return {
            "focus_summary": dict(self.focus_summary) if isinstance(self.focus_summary, dict) else {"status": "unknown"},
            "weakness_summary": dict(self.weakness_summary) if isinstance(self.weakness_summary, dict) else {"status": "unknown"},
            "emotion_summary": dict(self.emotion_summary) if isinstance(self.emotion_summary, dict) else {"status": "unknown"},
            "review_summary": dict(self.review_summary) if isinstance(self.review_summary, dict) else {"status": "unknown"},
            "last_event_id": self.last_event_id,
            "rebuilt_at": iso_utc(self.rebuilt_at),
            "updated_at": iso_utc(self.updated_at),
        }
