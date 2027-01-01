"""ACC-08 冷静期到期账号物理清理执行器（V1.0 生产加固）。

安全铁律：
1. 仅处理 request_type='delete'、status='cooling_off' 且 scheduled_at <= now 的申请，
   行锁复核防止与用户最后一刻撤回（cancel_delete_request）竞态；
2. 严格按外键逆序清除本人全部 25 张业务/PII 表，脱敏 user_account（释放 phone 与 OAuth
   绑定以便用户日后重新注册，status 置 'deleted' 令旧 JWT 立即 401），保留已脱敏的
   data_subject_request(status='completed') 作为合规审计凭据；
3. 仅在 DB 事务提交成功后删除本地存储文件，任何数据库回滚绝不误删磁盘文件。
"""

from datetime import datetime, timezone
import logging
from pathlib import Path
import shutil

from flask import current_app
from sqlalchemy import inspect, text

from app.common import storage
from app.common.response import iso_utc
from app.extensions import db
from app.modules.account import repository
from app.modules.account.models import DataSubjectRequest, utcnow_naive

logger = logging.getLogger(__name__)

# 严格按外键逆序排列的全部用户归属表（不含 user_account 与 data_subject_request）
PURGE_USER_TABLES: tuple[str, ...] = (
    "los_signal_feedback",
    "los_signal",
    "los_profile",
    "los_event",
    "palace_reward_log",
    "palace_item",
    "palace_room",
    "wrong_question",
    "solve_ocr_record",
    "solve_session",
    "timer_checkin",
    "timer_session",
    "brain_flashcard",
    "brain_chunk",
    "brain_diary",
    "brain_note",
    "brain_file",
    "notification_log",
    "twin_memory",
    "twin_message",
    "twin_profile",
    "ai_daily_quota",
    "user_oauth",
    "user_device",
    "user_profile",
)

_FILE_URL_SOURCES: tuple[tuple[str, str], ...] = (
    ("brain_file", "oss_url"),
    ("solve_session", "image_url"),
    ("solve_ocr_record", "image_url"),
)


def _to_utc_naive_ms(dt=None) -> datetime:
    if dt is None:
        base = utcnow_naive()
    elif dt.tzinfo is not None:
        base = dt.astimezone(timezone.utc).replace(tzinfo=None)
    else:
        base = dt
    return base.replace(microsecond=(base.microsecond // 1000) * 1000)


def _collect_user_file_urls(existing_tables: set[str], user_id: int) -> list[str]:
    urls: list[str] = []
    seen: set[str] = set()
    for table_name, col_name in _FILE_URL_SOURCES:
        if table_name not in existing_tables:
            continue
        rows = db.session.execute(
            text(f"SELECT {col_name} FROM {table_name} WHERE user_id = :uid AND {col_name} IS NOT NULL AND {col_name} != ''"),
            {"uid": int(user_id)},
        ).scalars().all()
        for url in rows:
            s = str(url).strip()
            if s and s not in seen:
                seen.add(s)
                urls.append(s)
    return urls


def _cleanup_user_local_dirs(user_id: int) -> None:
    """DB 提交成功后彻底清空本地存储中的用户目录（覆盖历史异常残留的孤儿文件），严格防路径穿越。"""
    backend = str(current_app.config.get("STORAGE_BACKEND", "local") or "local").strip().lower()
    if backend != "local":
        return
    upload_root = Path(current_app.config["UPLOAD_DIR"]).resolve()
    for ns in ("brain", "solve"):
        ns_dir = (upload_root / ns).resolve()
        target_dir = (ns_dir / str(int(user_id))).resolve()
        try:
            target_dir.relative_to(ns_dir)
        except ValueError:
            continue
        if target_dir == ns_dir or target_dir == upload_root:
            continue
        if target_dir.is_dir():
            shutil.rmtree(target_dir, ignore_errors=True)


def purge_expired_delete_requests(*, now_utc=None, dry_run: bool = False, limit: int = 50, fail_fast: bool = False) -> dict:
    """扫描并物理清理冷静期已满的注销申请（幂等，支持 dry_run，默认隔离单账号异常避免毒丸阻塞整批）。"""
    now = _to_utc_naive_ms(now_utc)
    max_batch = max(1, min(int(limit), 500))
    existing_tables = set(inspect(db.engine).get_table_names())

    candidates = (
        db.session.execute(
            db.select(DataSubjectRequest.id, DataSubjectRequest.user_id)
            .where(
                DataSubjectRequest.request_type == "delete",
                DataSubjectRequest.status == "cooling_off",
                DataSubjectRequest.scheduled_at.isnot(None),
                DataSubjectRequest.scheduled_at <= now,
            )
            .order_by(DataSubjectRequest.scheduled_at.asc(), DataSubjectRequest.id.asc())
            .limit(max_batch)
        )
        .all()
    )

    processed: list[dict] = []
    errors: list[dict] = []
    for req_id, user_id in candidates:
        file_urls: list[str] = []
        try:
            user = repository.get_user_by_id(user_id, for_update=True)
            req = (
                db.session.execute(
                    db.select(DataSubjectRequest)
                    .where(DataSubjectRequest.id == req_id, DataSubjectRequest.user_id == user_id)
                    .with_for_update()
                )
                .scalar_one_or_none()
            )
            if (
                user is None
                or req is None
                or req.status != "cooling_off"
                or req.scheduled_at is None
                or req.scheduled_at > now
            ):
                db.session.rollback()
                continue

            file_urls = _collect_user_file_urls(existing_tables, user_id)
            if dry_run:
                db.session.rollback()
                processed.append(
                    {
                        "request_id": req_id,
                        "user_id": user_id,
                        "dry_run": True,
                        "files_found": len(file_urls),
                    }
                )
                continue

            deleted_rows: dict[str, int] = {}
            total_deleted = 0
            for tbl in PURGE_USER_TABLES:
                if tbl not in existing_tables:
                    continue
                res = db.session.execute(text(f"DELETE FROM {tbl} WHERE user_id = :uid"), {"uid": int(user_id)})
                cnt = int(res.rowcount or 0)
                if cnt > 0:
                    deleted_rows[tbl] = cnt
                    total_deleted += cnt

            # 清理历史申请中的用户自填原因并关闭目标注销申请
            db.session.execute(
                text("UPDATE data_subject_request SET reason = '' WHERE user_id = :uid"),
                {"uid": int(user_id)},
            )
            req.status = "completed"
            req.completed_at = now
            req.updated_at = now
            req.result_summary = {
                "purged_rows": total_deleted,
                "purged_tables": deleted_rows,
                "purged_files": len(file_urls),
                "purged_at": iso_utc(now),
            }

            # 匿名化账号并释放手机号（phone=NULL），状态置 deleted 令旧 JWT 立即失效
            user.phone = None
            user.nickname = "已注销用户"
            user.avatar_url = ""
            user.grade = ""
            user.major = ""
            user.goal = ""
            user.status = "deleted"
            user.updated_at = now

            db.session.commit()
        except Exception as exc:
            db.session.rollback()
            logger.exception("account purge failed for request_id=%s user_id=%s", req_id, user_id)
            if fail_fast:
                raise
            errors.append({"request_id": req_id, "user_id": user_id, "error": type(exc).__name__})
            continue

        # 仅在 DB 事务提交成功后清理磁盘文件与本地残留用户目录
        for url in file_urls:
            storage.delete_stored_file(url)
        _cleanup_user_local_dirs(user_id)

        processed.append(
            {
                "request_id": req_id,
                "user_id": user_id,
                "dry_run": False,
                "purged_rows": total_deleted,
                "purged_files": len(file_urls),
            }
        )

    return {
        "checked_at": iso_utc(now),
        "dry_run": dry_run,
        "count": len(processed),
        "items": processed,
        "errors": errors,
    }
