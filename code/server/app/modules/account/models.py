"""account 数据模型：严格对齐 server/schema.sql（MySQL 8 / SQLite 双兼容）。"""

from datetime import datetime, timezone

from app.common.response import iso_utc
from app.extensions import db

BIGINT_ID = db.BigInteger().with_variant(db.Integer, "sqlite")


def utcnow_naive():
    """返回 UTC naive datetime，对应 schema.sql 的 DATETIME(3) 约定。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class UserAccount(db.Model):
    __tablename__ = "user_account"

    id = db.Column(BIGINT_ID, primary_key=True, autoincrement=True)
    phone = db.Column(db.String(20), nullable=False, unique=True)
    nickname = db.Column(db.String(20), nullable=False, default="")
    avatar_url = db.Column(db.String(255), nullable=False, default="")
    grade = db.Column(db.String(16), nullable=False, default="")
    major = db.Column(db.String(32), nullable=False, default="")
    goal = db.Column(db.String(128), nullable=False, default="")
    status = db.Column(db.String(16), nullable=False, default="active", index=True)
    last_login_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow_naive)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow_naive, onupdate=utcnow_naive)

    def to_dict(self):
        return {
            "id": self.id,
            "phone": self.phone,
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

    id = db.Column(BIGINT_ID, primary_key=True, autoincrement=True)
    user_id = db.Column(BIGINT_ID, db.ForeignKey("user_account.id"), nullable=False, unique=True)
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


class UserDevice(db.Model):
    __tablename__ = "user_device"
    __table_args__ = (db.UniqueConstraint("user_id", "device_id", name="uk_device_user"),)

    id = db.Column(BIGINT_ID, primary_key=True, autoincrement=True)
    user_id = db.Column(BIGINT_ID, db.ForeignKey("user_account.id"), nullable=False)
    device_id = db.Column(db.String(64), nullable=False)
    platform = db.Column(db.String(16), nullable=False, default="")
    last_active_at = db.Column(db.DateTime, nullable=True)
    revoked_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow_naive)
