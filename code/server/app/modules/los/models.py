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


class LosRule(db.Model):
    """LOS-03：全局决策规则字典（无 user_id，内置 5 条默认规则与频控参数）。"""

    __tablename__ = "los_rule"
    __table_args__ = (
        db.UniqueConstraint("code", name="uk_los_rule_code"),
        db.Index("idx_los_rule_enabled_priority", "enabled", "priority"),
    )

    id = db.Column(BIGINT_ID, primary_key=True, autoincrement=True)
    code = db.Column(db.String(64), nullable=False)
    name = db.Column(db.String(64), nullable=False)
    description = db.Column(db.String(255), nullable=False, default="")
    target_module = db.Column(db.String(16), nullable=False)
    signal_type = db.Column(db.String(32), nullable=False)
    condition_config = db.Column(db.JSON, nullable=True)
    cooldown_hours = db.Column(db.Integer, nullable=False, default=24)
    daily_limit = db.Column(db.Integer, nullable=False, default=1)
    priority = db.Column(db.Integer, nullable=False, default=50)
    enabled = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow_naive)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow_naive, onupdate=utcnow_naive)

    def to_dict(self):
        return {
            "code": self.code,
            "name": self.name,
            "description": self.description or "",
            "target_module": self.target_module,
            "signal_type": self.signal_type,
            "condition_config": dict(self.condition_config) if isinstance(self.condition_config, dict) else {},
            "cooldown_hours": int(self.cooldown_hours),
            "daily_limit": int(self.daily_limit),
            "priority": int(self.priority),
            "enabled": bool(self.enabled),
        }


class LosSignal(db.Model):
    """LOS-03/04/05/07：决策信号与跨模块反哺记录（单用户按 dedup_key 幂等去重）。"""

    __tablename__ = "los_signal"
    __table_args__ = (
        db.UniqueConstraint("user_id", "dedup_key", name="uk_los_signal_user_dedup"),
        db.Index("idx_los_signal_user_status", "user_id", "status", "created_at"),
        db.Index("idx_los_signal_user_target", "user_id", "target_module", "status"),
    )

    id = db.Column(BIGINT_ID, primary_key=True, autoincrement=True)
    user_id = db.Column(BIGINT_ID, db.ForeignKey("user_account.id"), nullable=False)
    rule_code = db.Column(db.String(64), nullable=False)
    source = db.Column(db.String(16), nullable=False, default="rule")
    target_module = db.Column(db.String(16), nullable=False)
    signal_type = db.Column(db.String(32), nullable=False)
    title = db.Column(db.String(128), nullable=False)
    content = db.Column(db.String(500), nullable=False)
    action_payload = db.Column(db.JSON, nullable=True)
    evidence = db.Column(db.JSON, nullable=True)
    priority = db.Column(db.Integer, nullable=False, default=50)
    status = db.Column(db.String(16), nullable=False, default="pending")
    dedup_key = db.Column(db.String(64), nullable=False)
    expires_at = db.Column(db.DateTime, nullable=True)
    delivered_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow_naive)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow_naive, onupdate=utcnow_naive)

    def to_dict(self):
        return {
            "id": self.id,
            "rule_code": self.rule_code,
            "source": self.source,
            "target_module": self.target_module,
            "signal_type": self.signal_type,
            "title": self.title,
            "content": self.content,
            "action_payload": dict(self.action_payload) if isinstance(self.action_payload, dict) else {},
            "evidence": dict(self.evidence) if isinstance(self.evidence, dict) else {},
            "priority": int(self.priority),
            "status": self.status,
            "expires_at": iso_utc(self.expires_at),
            "delivered_at": iso_utc(self.delivered_at),
            "created_at": iso_utc(self.created_at),
            "updated_at": iso_utc(self.updated_at),
        }


class LosSignalFeedback(db.Model):
    """LOS-06：信号采纳/忽略/完成闭环反馈（每用户每信号唯一记录）。"""

    __tablename__ = "los_signal_feedback"
    __table_args__ = (
        db.UniqueConstraint("user_id", "signal_id", name="uk_los_feedback_user_signal"),
        db.Index("idx_los_feedback_user_time", "user_id", "created_at"),
    )

    id = db.Column(BIGINT_ID, primary_key=True, autoincrement=True)
    user_id = db.Column(BIGINT_ID, db.ForeignKey("user_account.id"), nullable=False)
    signal_id = db.Column(BIGINT_ID, db.ForeignKey("los_signal.id"), nullable=False)
    action = db.Column(db.String(16), nullable=False)
    note = db.Column(db.String(200), nullable=False, default="")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow_naive)

    def to_dict(self):
        return {
            "id": self.id,
            "signal_id": self.signal_id,
            "action": self.action,
            "note": self.note or "",
            "created_at": iso_utc(self.created_at),
        }
