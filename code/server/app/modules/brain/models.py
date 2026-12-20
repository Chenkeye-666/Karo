"""brain 数据模型：严格对齐 server/schema.sql（MySQL 8 / SQLite 双兼容）。"""

from datetime import datetime, timezone

from sqlalchemy.dialects import mysql

from app.common.response import iso_utc
from app.common.subjects import DEFAULT_SUBJECT_TAG
from app.extensions import db

BIGINT_ID = mysql.BIGINT(unsigned=True).with_variant(db.Integer, "sqlite")
MEDIUM_TEXT = mysql.MEDIUMTEXT().with_variant(db.Text, "sqlite")


def utcnow_naive():
    """返回 UTC naive datetime，对应 schema.sql 的 DATETIME(3) 约定。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class BrainFile(db.Model):
    __tablename__ = "brain_file"
    __table_args__ = (db.UniqueConstraint("user_id", "hash", name="uk_file_user_hash"),)

    id = db.Column(BIGINT_ID, primary_key=True, autoincrement=True)
    user_id = db.Column(BIGINT_ID, db.ForeignKey("user_account.id"), nullable=False)
    title = db.Column(db.String(128), nullable=False)
    file_type = db.Column(db.String(16), nullable=False)
    oss_url = db.Column(db.String(255), nullable=False, default="")
    hash = db.Column(db.String(64), nullable=False, default="")
    subject_tag = db.Column(db.String(32), nullable=False, default=DEFAULT_SUBJECT_TAG)
    parse_status = db.Column(db.String(16), nullable=False, default="parsing")
    summary = db.Column(db.Text, nullable=True)
    deleted_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow_naive)

    def to_dict(self):
        return {
            "id": self.id,
            "title": self.title,
            "file_type": self.file_type,
            "oss_url": self.oss_url,
            "hash": self.hash,
            "subject_tag": self.subject_tag,
            "parse_status": self.parse_status,
            "summary": self.summary or "",
            "created_at": iso_utc(self.created_at),
        }


class BrainNote(db.Model):
    __tablename__ = "brain_note"
    __table_args__ = (
        db.Index("idx_note_user_time", "user_id", "created_at"),
        db.Index("idx_note_user_updated", "user_id", "updated_at"),
    )

    id = db.Column(BIGINT_ID, primary_key=True, autoincrement=True)
    user_id = db.Column(BIGINT_ID, db.ForeignKey("user_account.id"), nullable=False)
    title = db.Column(db.String(128), nullable=False)
    content_md = db.Column(MEDIUM_TEXT, nullable=False)
    tags = db.Column(db.JSON, nullable=True)
    version = db.Column(db.Integer, nullable=False, default=1)
    deleted_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow_naive)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow_naive, onupdate=utcnow_naive)

    def to_dict(self):
        return {
            "id": self.id,
            "title": self.title,
            "content_md": self.content_md,
            "tags": list(self.tags or []),
            "version": self.version,
            "created_at": iso_utc(self.created_at),
            "updated_at": iso_utc(self.updated_at),
        }

    def to_list_dict(self, summary: str):
        return {
            "id": self.id,
            "title": self.title,
            "summary": summary,
            "tags": list(self.tags or []),
            "version": self.version,
            "updated_at": iso_utc(self.updated_at),
        }


class BrainDiary(db.Model):
    __tablename__ = "brain_diary"
    __table_args__ = (db.Index("idx_diary_user_date", "user_id", "entry_date"),)

    id = db.Column(BIGINT_ID, primary_key=True, autoincrement=True)
    user_id = db.Column(BIGINT_ID, db.ForeignKey("user_account.id"), nullable=False)
    entry_date = db.Column(db.Date, nullable=False)
    mood = db.Column(db.String(16), nullable=False, default="")
    content = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow_naive)

    def to_dict(self):
        return {
            "id": self.id,
            "entry_date": self.entry_date.isoformat() if self.entry_date else None,
            "mood": self.mood,
            "content": self.content,
            "created_at": iso_utc(self.created_at),
        }


class BrainChunk(db.Model):
    __tablename__ = "brain_chunk"
    __table_args__ = (db.Index("idx_chunk_user_source", "user_id", "source_type", "source_id"),)

    id = db.Column(BIGINT_ID, primary_key=True, autoincrement=True)
    user_id = db.Column(BIGINT_ID, db.ForeignKey("user_account.id"), nullable=False)
    source_type = db.Column(db.String(16), nullable=False)
    source_id = db.Column(BIGINT_ID, nullable=False)
    seq = db.Column(db.Integer, nullable=False, default=0)
    content = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow_naive)

    def to_dict(self):
        return {
            "seq": self.seq,
            "content": self.content,
        }
