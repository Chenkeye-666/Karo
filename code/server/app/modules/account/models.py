"""account 数据模型：严格对齐 server/schema.sql（MySQL 8 / SQLite 双兼容）。"""

from datetime import datetime, timezone

from sqlalchemy.dialects import mysql

from app.common.response import iso_utc
from app.extensions import db

BIGINT_ID = mysql.BIGINT(unsigned=True).with_variant(db.Integer, "sqlite")


def utcnow_naive():
    """返回 UTC naive datetime，对应 schema.sql 的 DATETIME(3) 约定。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class UserAccount(db.Model):
    __tablename__ = "user_account"
    __table_args__ = (
        db.UniqueConstraint("phone", name="uk_user_phone"),
        db.Index("idx_user_status", "status"),
    )

    id = db.Column(BIGINT_ID, primary_key=True, autoincrement=True)
    phone = db.Column(db.String(20), nullable=True)
    nickname = db.Column(db.String(20), nullable=False, default="")
    avatar_url = db.Column(db.String(255), nullable=False, default="")
    grade = db.Column(db.String(16), nullable=False, default="")
    major = db.Column(db.String(32), nullable=False, default="")
    goal = db.Column(db.String(128), nullable=False, default="")
    status = db.Column(db.String(16), nullable=False, default="active")
    last_login_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow_naive)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow_naive, onupdate=utcnow_naive)

    def to_dict(self):
        return {
            "id": self.id,
            "phone": self.phone or "",
            "nickname": self.nickname,
            "avatar_url": self.avatar_url,
            "grade": self.grade,
            "major": self.major,
            "goal": self.goal,
            "status": self.status,
            "last_login_at": iso_utc(self.last_login_at),
            "created_at": iso_utc(self.created_at),
            "updated_at": iso_utc(self.updated_at),
        }


class UserProfile(db.Model):
    __tablename__ = "user_profile"
    __table_args__ = (db.UniqueConstraint("user_id", name="uk_profile_user"),)

    id = db.Column(BIGINT_ID, primary_key=True, autoincrement=True)
    user_id = db.Column(BIGINT_ID, db.ForeignKey("user_account.id"), nullable=False)
    personality = db.Column(db.JSON, nullable=True)
    habits = db.Column(db.JSON, nullable=True)
    aesthetic = db.Column(db.JSON, nullable=True)
    weakness = db.Column(db.JSON, nullable=True)
    emotion_tendency = db.Column(db.JSON, nullable=True)
    questionnaire_version = db.Column(db.String(16), nullable=False, default="v0")
    completed_at = db.Column(db.DateTime, nullable=True)
    show_online = db.Column(db.Boolean, nullable=False, default=True)
    personalized_rec = db.Column(db.Boolean, nullable=False, default=True)
    push_enabled = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow_naive)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow_naive, onupdate=utcnow_naive)

    def privacy_dict(self):
        return {
            "show_online": bool(self.show_online),
            "personalized_rec": bool(self.personalized_rec),
            "push_enabled": bool(self.push_enabled),
        }

    def to_dict(self):
        return {
            "personality": list(self.personality or []),
            "habits": list(self.habits or []),
            "aesthetic": list(self.aesthetic or []),
            "weakness": list(self.weakness or []),
            "emotion_tendency": list(self.emotion_tendency or []),
            "questionnaire_version": self.questionnaire_version,
            "completed_at": iso_utc(self.completed_at),
            "privacy": self.privacy_dict(),
        }


class UserDevice(db.Model):
    __tablename__ = "user_device"
    __table_args__ = (db.UniqueConstraint("user_id", "device_id", name="uk_device_user"),)

    id = db.Column(BIGINT_ID, primary_key=True, autoincrement=True)
    user_id = db.Column(BIGINT_ID, db.ForeignKey("user_account.id"), nullable=False)
    device_id = db.Column(db.String(64), nullable=False)
    platform = db.Column(db.String(16), nullable=False, default="")
    last_active_at = db.Column(db.DateTime, nullable=True)
    revoked_at = db.Column(db.DateTime, nullable=True)
    token_version = db.Column(db.Integer, nullable=False, default=1)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow_naive)

    def to_dict(self):
        return {
            "id": self.id,
            "device_id": self.device_id,
            "platform": self.platform,
            "last_active_at": iso_utc(self.last_active_at),
            "created_at": iso_utc(self.created_at),
        }


class UserOAuth(db.Model):
    __tablename__ = "user_oauth"
    __table_args__ = (
        db.UniqueConstraint("provider", "openid", name="uk_oauth_provider_openid"),
        db.Index("idx_oauth_user", "user_id"),
    )

    id = db.Column(BIGINT_ID, primary_key=True, autoincrement=True)
    user_id = db.Column(BIGINT_ID, db.ForeignKey("user_account.id"), nullable=False)
    provider = db.Column(db.String(16), nullable=False, default="wechat")
    openid = db.Column(db.String(64), nullable=False)
    unionid = db.Column(db.String(64), nullable=False, default="")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow_naive)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow_naive, onupdate=utcnow_naive)


class DataSubjectRequest(db.Model):
    """ACC-08（V0.3 骨架）：个人学习数据导出与 7 天冷静期注销申请记录。"""

    __tablename__ = "data_subject_request"
    __table_args__ = (db.Index("idx_dsr_user_type_status", "user_id", "request_type", "status"),)

    id = db.Column(BIGINT_ID, primary_key=True, autoincrement=True)
    user_id = db.Column(BIGINT_ID, db.ForeignKey("user_account.id"), nullable=False)
    request_type = db.Column(db.String(16), nullable=False)
    status = db.Column(db.String(16), nullable=False, default="pending")
    reason = db.Column(db.String(200), nullable=False, default="")
    scheduled_at = db.Column(db.DateTime, nullable=True)
    completed_at = db.Column(db.DateTime, nullable=True)
    cancelled_at = db.Column(db.DateTime, nullable=True)
    result_summary = db.Column(db.JSON, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow_naive)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow_naive, onupdate=utcnow_naive)

    def to_dict(self):
        return {
            "id": self.id,
            "request_type": self.request_type,
            "status": self.status,
            "reason": self.reason,
            "scheduled_at": iso_utc(self.scheduled_at),
            "completed_at": iso_utc(self.completed_at),
            "cancelled_at": iso_utc(self.cancelled_at),
            "result_summary": dict(self.result_summary) if isinstance(self.result_summary, dict) else {},
            "created_at": iso_utc(self.created_at),
            "updated_at": iso_utc(self.updated_at),
        }
