"""公共基础设施数据模型：严格对齐 server/schema.sql（MySQL 8 / SQLite 双兼容）。"""

from datetime import datetime, timezone

from sqlalchemy.dialects import mysql

from app.extensions import db

BIGINT_ID = mysql.BIGINT(unsigned=True).with_variant(db.Integer, "sqlite")


def _utcnow_naive():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class AiDailyQuota(db.Model):
    """单用户每日 AI 调用额度计数（按服务端 UTC 日与 scope='llm'|'ocr' 分桶持久化）。"""

    __tablename__ = "ai_daily_quota"
    __table_args__ = (db.Index("idx_quota_date", "quota_date"),)

    user_id = db.Column(BIGINT_ID, primary_key=True, nullable=False)
    quota_date = db.Column(db.String(10), primary_key=True, nullable=False)
    scope = db.Column(db.String(16), primary_key=True, nullable=False, default="llm")
    used_count = db.Column(db.Integer, nullable=False, default=0)
    updated_at = db.Column(db.DateTime, nullable=False, default=_utcnow_naive, onupdate=_utcnow_naive)
