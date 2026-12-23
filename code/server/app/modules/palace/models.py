"""palace 模块 ORM 模型：palace_room、palace_item 与 palace_skin（DDL 以 schema.sql 为准）。"""

from datetime import datetime, timezone

from sqlalchemy import DateTime, TypeDecorator
from sqlalchemy.dialects import mysql

from app.common.response import iso_utc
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

ITEM_TYPES = ("bookshelf", "desk", "box", "frame", "plant", "lamp")
LINK_TYPES = ("file", "note", "wrong", "none")
DEFAULT_THEME = "library"
DEFAULT_GRID = 10
MAX_ITEMS = 20
MAX_INT64 = (1 << 63) - 1
DEFAULT_ITEMS = (("bookshelf", 0, 0, 0), ("desk", 1, 0, 1))  # (item_type, grid_x, grid_y, z_index)

THEME_IDS = ("library", "forest", "ocean")

REWARD_CATALOG = (
    {"code": "first_focus", "name": "启航台灯", "item_type": "lamp", "skin_id": "reward_lamp_first", "metric": "total_checkin_days", "threshold": 1},
    {"code": "streak_3", "name": "恒心绿植", "item_type": "plant", "skin_id": "reward_plant_streak3", "metric": "max_streak", "threshold": 3},
    {"code": "upload_3_files", "name": "知识百宝箱", "item_type": "box", "skin_id": "reward_box_upload3", "metric": "file_count", "threshold": 3},
    {"code": "review_5", "name": "星光相框", "item_type": "frame", "skin_id": "reward_frame_review5", "metric": "review_total", "threshold": 5},
    {"code": "palace_5_items", "name": "博学书架", "item_type": "bookshelf", "skin_id": "reward_bookshelf_5", "metric": "item_count", "threshold": 5},
)

THEME_CATALOG = (
    {"id": "library", "name": "星夜书房", "unlock_condition": "默认解锁"},
    {"id": "forest", "name": "静谧森林", "unlock_condition": "累计打卡 ≥3 天，或宫殿累计复习 ≥5 次"},
    {"id": "ocean", "name": "深海星穹", "unlock_condition": "累计打卡 ≥7 天，或宫殿累计复习 ≥15 次"},
)


class PalaceRoom(db.Model):
    """宫殿房间。"""

    __tablename__ = "palace_room"
    __table_args__ = (db.UniqueConstraint("user_id", name="uk_room_user"),)

    id = db.Column(BIGINT_ID, primary_key=True, autoincrement=True)
    user_id = db.Column(BIGINT_ID, db.ForeignKey("user_account.id"), nullable=False)
    theme = db.Column(db.String(32), nullable=False, default=DEFAULT_THEME)
    grid_w = db.Column(db.Integer, nullable=False, default=DEFAULT_GRID)
    grid_h = db.Column(db.Integer, nullable=False, default=DEFAULT_GRID)
    created_at = db.Column(UTCDateTime(), nullable=False, default=_utcnow)
    updated_at = db.Column(UTCDateTime(), nullable=False, default=_utcnow, onupdate=_utcnow)


class PalaceItem(db.Model):
    """宫殿物品。"""

    __tablename__ = "palace_item"
    __table_args__ = (
        db.UniqueConstraint("room_id", "grid_x", "grid_y", name="uk_item_slot"),
        db.Index("idx_item_user", "user_id"),
        db.Index("idx_item_user_link", "user_id", "link_type", "link_id"),
    )

    id = db.Column(BIGINT_ID, primary_key=True, autoincrement=True)
    room_id = db.Column(BIGINT_ID, db.ForeignKey("palace_room.id"), nullable=False)
    user_id = db.Column(BIGINT_ID, db.ForeignKey("user_account.id"), nullable=False)
    item_type = db.Column(db.String(32), nullable=False)
    skin_id = db.Column(db.String(32), nullable=False, default="")
    grid_x = db.Column(db.Integer, nullable=False, default=0)
    grid_y = db.Column(db.Integer, nullable=False, default=0)
    z_index = db.Column(db.Integer, nullable=False, default=0)
    link_type = db.Column(db.String(16), nullable=False, default="none")
    link_id = db.Column(BIGINT_ID, nullable=True)
    name = db.Column(db.String(64), nullable=False, default="")
    is_reward = db.Column(db.Boolean, nullable=False, default=False)
    review_count = db.Column(db.Integer, nullable=False, default=0)
    last_review_at = db.Column(UTCDateTime(), nullable=True)
    version = db.Column(db.Integer, nullable=False, default=1)
    created_at = db.Column(UTCDateTime(), nullable=False, default=_utcnow)
    updated_at = db.Column(UTCDateTime(), nullable=False, default=_utcnow, onupdate=_utcnow)

    def to_dict(self):
        return {
            "id": self.id,
            "room_id": self.room_id,
            "item_type": self.item_type,
            "skin_id": self.skin_id,
            "grid_x": self.grid_x,
            "grid_y": self.grid_y,
            "z_index": self.z_index,
            "link_type": self.link_type,
            "link_id": self.link_id,
            "name": self.name,
            "is_reward": self.is_reward,
            "review_count": self.review_count,
            "last_review_at": iso_utc(self.last_review_at),
        }


class PalaceSkin(db.Model):
    """物品皮肤字典（全局字典表，无 user_id；4 列闭环，DDL 以 schema.sql 为准）。

    主键为 skin_id（VARCHAR(32)），非自增整型，故不使用 BIGINT_ID。
    """

    __tablename__ = "palace_skin"

    skin_id = db.Column(db.String(32), primary_key=True)
    item_type = db.Column(db.String(32), nullable=False)
    image_url = db.Column(db.String(255), nullable=False, default="")
    unlock_condition = db.Column(db.String(128), nullable=False, default="")


class PalaceRewardLog(db.Model):
    """宫殿奖励发放日志（PLS-06）：每用户每成就一条，防重复发放。"""

    __tablename__ = "palace_reward_log"
    __table_args__ = (
        db.UniqueConstraint("user_id", "achievement_code", name="uk_reward_user_code"),
        db.Index("idx_reward_user", "user_id"),
    )

    id = db.Column(BIGINT_ID, primary_key=True, autoincrement=True)
    user_id = db.Column(BIGINT_ID, db.ForeignKey("user_account.id"), nullable=False)
    achievement_code = db.Column(db.String(32), nullable=False)
    status = db.Column(db.String(16), nullable=False, default="pending_slot")
    item_id = db.Column(BIGINT_ID, nullable=True)
    granted_at = db.Column(UTCDateTime(), nullable=True)
    created_at = db.Column(UTCDateTime(), nullable=False, default=_utcnow)
