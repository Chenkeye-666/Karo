"""brain 服务层：实现 W4 7 个端点（BRN-01/02/03/05）及供 palace PLS-03/04 调用的只读归属校验。"""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import hashlib
import io
import logging
from pathlib import Path
import re
import threading
import xml.etree.ElementTree as ET
import zipfile

from flask import current_app
from sqlalchemy.exc import IntegrityError

from app.common import storage
from app.common.errors import ApiError
from app.common.subjects import DEFAULT_SUBJECT_TAG, normalize_subject_filter, normalize_subject_tag
from app.extensions import db
from app.modules.account import service as account_service
from app.modules.brain import repository
from app.modules.brain.models import utcnow_naive

logger = logging.getLogger(__name__)

EXT_TO_FILE_TYPE = {
    ".pdf": "pdf",
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".doc": "word",
    ".docx": "word",
    ".txt": "txt",
}

CHUNK_SIZE = 500
SUMMARY_MAX_LEN = 200
MAX_INT64 = (1 << 63) - 1
DEFAULT_MAX_DOCX_XML_BYTES = 10 * 1024 * 1024
DEFAULT_MAX_CHUNKS = 500
DOCX_MAX_XML_ELEMENTS = 200_000
DOCX_READ_CHUNK_BYTES = 64 * 1024
OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

_PARSE_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="brain-parse")
_PARSE_QUEUE_SLOTS = threading.BoundedSemaphore(16)


def _split_chunks(text: str, chunk_size: int = CHUNK_SIZE, max_chunks: int | None = None) -> list[str]:
    """将纯文本规范空白并按固定长度切成非空切片列表（带上限保护防大文件写爆切片表）。"""
    normalized = re.sub(r"\r\n?", "\n", text or "").strip()
    if not normalized:
        return []
    cap = max_chunks if max_chunks is not None else DEFAULT_MAX_CHUNKS
    chunks = []
    for i in range(0, len(normalized), chunk_size):
        piece = normalized[i : i + chunk_size].strip()
        if piece:
            chunks.append(piece)
            if cap > 0 and len(chunks) >= cap:
                break
    return chunks


def _make_summary(text: str, fallback: str) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    if not cleaned:
        return fallback[:SUMMARY_MAX_LEN]
    if len(cleaned) <= SUMMARY_MAX_LEN:
        return cleaned
    return cleaned[: SUMMARY_MAX_LEN - 1] + "…"


def _decode_text(raw_bytes: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw_bytes.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def _read_zip_member_bounded(zf: zipfile.ZipFile, member_name: str, max_bytes: int) -> bytes:
    """流式读取压缩条目并强制限制解压后字节数（不轻信 ZipInfo.file_size，防 Zip Bomb）。"""
    chunks = []
    total = 0
    with zf.open(member_name, "r") as stream:
        while True:
            part = stream.read(DOCX_READ_CHUNK_BYTES)
            if not part:
                break
            total += len(part)
            if total > max_bytes:
                raise ValueError("DOCX 文档解压体积超限")
            chunks.append(part)
    return b"".join(chunks)


def _extract_docx_text(raw_bytes: bytes, max_xml_bytes: int = DEFAULT_MAX_DOCX_XML_BYTES) -> str:
    """安全单遍解析 DOCX 文本：防 Zip Bomb、拒 DTD/ENTITY、单遍栈式解析避免嵌套 <p> O(N^2) 与重复拼接。"""
    with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
        if "word/document.xml" not in zf.namelist():
            raise ValueError("无效的 docx 文件：缺少 word/document.xml")
        xml_bytes = _read_zip_member_bounded(zf, "word/document.xml", max_xml_bytes)

    head = xml_bytes[:4096].upper()
    if b"<!DOCTYPE" in head or b"<!ENTITY" in head:
        raise ValueError("DOCX XML 含不安全 DTD/ENTITY 声明")

    paragraphs = []
    p_stack: list[list[str]] = []
    elem_count = 0

    for event, elem in ET.iterparse(io.BytesIO(xml_bytes), events=("start", "end")):
        tag = elem.tag
        is_p = tag.endswith("}p") or tag == "p"
        is_t = tag.endswith("}t") or tag == "t"

        if event == "start":
            elem_count += 1
            if elem_count > DOCX_MAX_XML_ELEMENTS:
                raise ValueError("DOCX XML 节点数超限")
            if is_p:
                p_stack.append([])
        else:
            if is_t and elem.text and p_stack:
                p_stack[-1].append(elem.text)
            elif is_p and p_stack:
                line = "".join(p_stack.pop()).strip()
                if line:
                    paragraphs.append(line)
            elem.clear()

    return "\n".join(paragraphs)


def _extract_pdf_text(raw_bytes: bytes) -> str:
    if not raw_bytes.startswith(b"%PDF-"):
        raise ValueError("无效的 PDF 文件头")
    # 轻量提取未压缩 PDF 文本串，无法直接提取时由上层生成结构化摘要，不引入重型 C 依赖
    decoded = raw_bytes.decode("latin-1", errors="ignore")
    parts = re.findall(r"\(([^()\\]{2,200})\)", decoded)
    readable = [p.strip() for p in parts if sum(ch.isprintable() for ch in p) >= len(p) * 0.8]
    return " ".join(readable).strip()


def _extract_file_content(
    title: str,
    file_type: str,
    ext: str,
    raw_bytes: bytes,
    *,
    max_xml_bytes: int = DEFAULT_MAX_DOCX_XML_BYTES,
    max_chunks: int = DEFAULT_MAX_CHUNKS,
) -> tuple[str, list[str]]:
    """按文件类型抽取文本并生成 (summary, chunks)。解析损坏文件抛 ValueError 交由上层标 failed。"""
    size_bytes = len(raw_bytes)
    fallback_text = f"{file_type.upper()} 资料《{title}》（{size_bytes} 字节），已入库可关联记忆宫殿复习。"

    if file_type == "txt":
        text = _decode_text(raw_bytes).strip()
        chunks = _split_chunks(text, max_chunks=max_chunks) or [fallback_text]
        return _make_summary(text, fallback_text), chunks

    if file_type == "word":
        if ext == ".docx":
            text = _extract_docx_text(raw_bytes, max_xml_bytes=max_xml_bytes)
            chunks = _split_chunks(text, max_chunks=max_chunks) or [fallback_text]
            return _make_summary(text, fallback_text), chunks
        if not raw_bytes.startswith(OLE2_MAGIC):
            raise ValueError("无效的 .doc 文件头")
        # 旧版二进制 .doc 无重型解析器，校验魔数后保留基础摘要切片
        return _make_summary("", fallback_text), [fallback_text]

    if file_type == "pdf":
        text = _extract_pdf_text(raw_bytes)
        chunks = _split_chunks(text, max_chunks=max_chunks) or [fallback_text]
        return _make_summary(text, fallback_text), chunks

    if file_type == "image":
        if ext == ".png" and not raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("无效的 PNG 图片文件头")
        if ext in (".jpg", ".jpeg") and not raw_bytes.startswith(b"\xff\xd8\xff"):
            raise ValueError("无效的 JPEG 图片文件头")
        return _make_summary("", fallback_text), [fallback_text]

    raise ValueError(f"不支持的文件类型：{file_type}")


def _parse_and_persist(user_id: int, file_id: int, title: str, file_type: str, ext: str, oss_url: str) -> None:
    """从存储读取文件执行解析并写回 brain_chunk + 更新 brain_file.parse_status（ok / failed）。"""
    rec = repository.get_file_by_id(user_id, file_id)
    if rec is None:
        return
    try:
        raw_bytes = storage.read_stored_bytes(oss_url)
        max_xml_bytes = int(current_app.config.get("BRAIN_MAX_DOCX_XML_BYTES", DEFAULT_MAX_DOCX_XML_BYTES))
        max_chunks = int(current_app.config.get("BRAIN_MAX_CHUNKS", DEFAULT_MAX_CHUNKS))
        summary, chunks = _extract_file_content(
            title,
            file_type,
            ext,
            raw_bytes,
            max_xml_bytes=max_xml_bytes,
            max_chunks=max_chunks,
        )
        repository.replace_chunks(user_id, "file", file_id, chunks)
        rec.summary = summary
        rec.parse_status = "ok"
        db.session.commit()
    except (ValueError, zipfile.BadZipFile, ET.ParseError) as exc:
        logger.warning("brain file parse rejected: user_id=%s file_id=%s reason=%s", user_id, file_id, exc)
        db.session.rollback()
        try:
            rec = repository.get_file_by_id(user_id, file_id)
            if rec is not None:
                rec.parse_status = "failed"
                db.session.commit()
        except Exception:
            logger.exception("brain file failed-status update failed: user_id=%s file_id=%s", user_id, file_id)
            db.session.rollback()
    except Exception:
        logger.exception("brain file parse failed unexpectedly: user_id=%s file_id=%s", user_id, file_id)
        db.session.rollback()
        try:
            rec = repository.get_file_by_id(user_id, file_id)
            if rec is not None:
                rec.parse_status = "failed"
                db.session.commit()
        except Exception:
            logger.exception("brain file failed-status update failed: user_id=%s file_id=%s", user_id, file_id)
            db.session.rollback()


def _run_parse_in_app_context(app, user_id: int, file_id: int, title: str, file_type: str, ext: str, oss_url: str) -> None:
    try:
        with app.app_context():
            try:
                _parse_and_persist(user_id, file_id, title, file_type, ext, oss_url)
            finally:
                db.session.remove()
    finally:
        _PARSE_QUEUE_SLOTS.release()


def _basename_cross_os(filename: str) -> str:
    """同时切分 Windows 反斜杠与 POSIX 正斜杠，并过滤控制字符，防跨系统路径泄露到标题。"""
    raw = str(filename or "").replace("\\", "/")
    base = raw.rsplit("/", 1)[-1]
    return re.sub(r"[\x00-\x1f\x7f]+", "", base).strip()


def _normalize_title(filename: str) -> str:
    base = _basename_cross_os(filename) or "未命名资料"
    if len(base) > 128:
        suffix = Path(base).suffix
        stem = Path(base).stem[: max(1, 128 - len(suffix))]
        base = f"{stem}{suffix}"[:128]
    return base


def _format_size_limit(max_bytes: int) -> str:
    if max_bytes >= 1024 * 1024 and max_bytes % (1024 * 1024) == 0:
        return f"{max_bytes // (1024 * 1024)}MB"
    if max_bytes >= 1024 * 1024:
        return f"{max_bytes / (1024 * 1024):.1f}MB"
    return f"{max_bytes} 字节"


def _resolve_upload_filename(file_storage, payload: dict) -> tuple[str, str]:
    """优先采用表单显式透传的原始文件名（小程序 selected.name），扩展名缺失时回退 multipart 文件名。"""
    form_name = _basename_cross_os(payload.get("filename") or "")
    upload_name = _basename_cross_os(getattr(file_storage, "filename", "") or "")
    chosen = form_name or upload_name
    ext = Path(chosen).suffix.lower()
    if not ext and upload_name:
        ext = Path(upload_name).suffix.lower()
        if ext and chosen:
            chosen = f"{chosen}{ext}"
    return chosen, ext


def upload_file(user_id: int, file_storage, payload: dict) -> dict:
    """BRN-01：上传学习资料（白名单 ≤20MB + SHA256 去重 + 失败/卡死可重试 + 异步解析切片）。"""
    account_service.ensure_active_user(user_id)

    if file_storage is None or not getattr(file_storage, "filename", ""):
        raise ApiError("VALIDATION_ERROR", "请上传有效的 file 文件", 422)

    filename, ext = _resolve_upload_filename(file_storage, payload)
    file_type = EXT_TO_FILE_TYPE.get(ext)
    if file_type is None:
        raise ApiError("VALIDATION_ERROR", "仅支持 pdf、png、jpg、jpeg、doc、docx、txt 格式", 422)

    max_bytes = int(current_app.config.get("BRAIN_MAX_FILE_BYTES", 20 * 1024 * 1024))
    raw_bytes = file_storage.read(max_bytes + 1)
    if not raw_bytes:
        raise ApiError("VALIDATION_ERROR", "上传文件内容不能为空", 422)
    if len(raw_bytes) > max_bytes:
        raise ApiError("FILE_TOO_LARGE", f"文件大小不能超过 {_format_size_limit(max_bytes)}", 413)

    file_hash = hashlib.sha256(raw_bytes).hexdigest()
    title = _normalize_title(filename)
    raw_subject = (payload.get("subject_tag") or "").strip()
    subject_tag = normalize_subject_tag(raw_subject)
    now = utcnow_naive()
    stale_seconds = int(current_app.config.get("BRAIN_STALE_PARSING_SECONDS", 300))
    stale_before = now - timedelta(seconds=stale_seconds)

    existing = repository.get_file_by_hash(user_id, file_hash)
    if existing is not None:
        is_retryable = existing.parse_status == "failed" or (
            existing.parse_status == "parsing" and existing.created_at <= stale_before
        )
        if not is_retryable:
            raise ApiError("FILE_DUPLICATE", "该文件已上传，无需重复上传", 409)

        oss_url = storage.save_bytes(user_id, filename, raw_bytes, namespace="brain")
        old_url = existing.oss_url
        if raw_subject:
            retry_subject = subject_tag
        elif not (existing.subject_tag or "").strip():
            retry_subject = DEFAULT_SUBJECT_TAG
        else:
            retry_subject = None
        try:
            claimed = repository.claim_file_for_retry(
                user_id,
                existing.id,
                title=title,
                file_type=file_type,
                oss_url=oss_url,
                subject_tag=retry_subject,
                stale_before=stale_before,
                now=now,
            )
            if not claimed:
                db.session.rollback()
                storage.delete_stored_file(oss_url)
                raise ApiError("FILE_DUPLICATE", "该文件已上传，无需重复上传", 409)
            db.session.commit()
        except ApiError:
            raise
        except Exception:
            db.session.rollback()
            storage.delete_stored_file(oss_url)
            raise
        if old_url and old_url != oss_url:
            storage.delete_stored_file(old_url)
        db.session.expire(existing)
        rec = repository.get_file_by_id(user_id, existing.id)
    else:
        oss_url = storage.save_bytes(user_id, filename, raw_bytes, namespace="brain")
        try:
            rec = repository.create_brain_file(
                user_id,
                title=title,
                file_type=file_type,
                oss_url=oss_url,
                file_hash=file_hash,
                subject_tag=subject_tag,
                now=now,
            )
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            storage.delete_stored_file(oss_url)
            raise ApiError("FILE_DUPLICATE", "该文件已上传，无需重复上传", 409) from None
        except Exception:
            db.session.rollback()
            storage.delete_stored_file(oss_url)
            raise

    if current_app.config.get("BRAIN_ASYNC_PARSE", True):
        if _PARSE_QUEUE_SLOTS.acquire(blocking=False):
            app_obj = current_app._get_current_object()
            try:
                _PARSE_EXECUTOR.submit(
                    _run_parse_in_app_context, app_obj, user_id, rec.id, title, file_type, ext, rec.oss_url
                )
            except Exception:
                _PARSE_QUEUE_SLOTS.release()
                raise
            return rec.to_dict()
        # 异步队列满载时降级同步解析，避免无界内存队列堆积
        logger.warning("brain parse queue saturated, falling back to sync parse: file_id=%s", rec.id)

    _parse_and_persist(user_id, rec.id, title, file_type, ext, rec.oss_url)
    refreshed = repository.get_file_by_id(user_id, rec.id)
    return (refreshed or rec).to_dict()


def list_files(user_id: int, params: dict) -> dict:
    """BRN-05：按关键词 / 文件类型 / 科目标签筛选分页返回本人文件。"""
    account_service.ensure_active_user(user_id)
    items, total = repository.list_brain_files(
        user_id,
        keyword=params.get("keyword"),
        file_type=params.get("file_type"),
        subject_tag=normalize_subject_filter(params.get("subject_tag")),
        page=params["page"],
        page_size=params["page_size"],
    )
    return {
        "items": [item.to_dict() for item in items],
        "total": total,
        "page": params["page"],
    }


def get_file(user_id: int, file_id: int) -> dict:
    """BRN-01：文件详情 + 切片列表（越权或不存在 404）。"""
    account_service.ensure_active_user(user_id)
    if file_id < 1 or file_id > MAX_INT64:
        raise ApiError("NOT_FOUND", "文件不存在或不属于当前用户", 404)
    rec = repository.get_file_by_id(user_id, file_id)
    if rec is None:
        raise ApiError("NOT_FOUND", "文件不存在或不属于当前用户", 404)
    chunks = repository.list_chunks(user_id, "file", file_id)
    data = rec.to_dict()
    data["chunks"] = [c.to_dict() for c in chunks]
    return data


def create_note(user_id: int, payload: dict) -> dict:
    """BRN-02：创建 Markdown 笔记并同步写入切片（≤2 万字）。"""
    account_service.ensure_active_user(user_id)
    now = utcnow_naive()
    note = repository.create_brain_note(
        user_id,
        title=payload["title"],
        content_md=payload["content_md"],
        tags=payload.get("tags") or [],
        now=now,
    )
    max_chunks = int(current_app.config.get("BRAIN_MAX_CHUNKS", DEFAULT_MAX_CHUNKS))
    chunks = _split_chunks(payload["content_md"], max_chunks=max_chunks)
    if chunks:
        repository.replace_chunks(user_id, "note", note.id, chunks, now=now)
    db.session.commit()
    return note.to_dict()


def get_note(user_id: int, note_id: int) -> dict:
    """BRN-02：读取本人 Markdown 笔记详情（越权或不存在 404）。"""
    account_service.ensure_active_user(user_id)
    if note_id < 1 or note_id > MAX_INT64:
        raise ApiError("NOT_FOUND", "笔记不存在或不属于当前用户", 404)
    note = repository.get_note_by_id(user_id, note_id)
    if note is None:
        raise ApiError("NOT_FOUND", "笔记不存在或不属于当前用户", 404)
    return note.to_dict()


def create_diary(user_id: int, payload: dict) -> dict:
    """BRN-03：写学习日记（同日允许记录多篇）。"""
    account_service.ensure_active_user(user_id)
    diary = repository.create_brain_diary(
        user_id,
        entry_date=payload["entry_date"],
        mood=payload.get("mood") or "",
        content=payload["content"],
    )
    db.session.commit()
    return diary.to_dict()


def list_diaries(user_id: int, params: dict) -> dict:
    """BRN-03：学习日记时间线（支持日期范围筛选与分页）。"""
    account_service.ensure_active_user(user_id)
    items, total = repository.list_brain_diaries(
        user_id,
        start_date=params.get("start_date"),
        end_date=params.get("end_date"),
        page=params["page"],
        page_size=params["page_size"],
    )
    return {
        "items": [item.to_dict() for item in items],
        "total": total,
        "page": params["page"],
    }


def get_linkable_resource(user_id: int, resource_type: str, resource_id: int) -> dict | None:
    """跨模块只读归属校验（专供 palace PLS-03/04 调用，只返回纯 dict，绝不暴露 ORM 对象）。

    - resource_type='file'：返回 {id, type, title, content, parse_status}；仅当存在且归属 user_id 返回，否则 None；
    - resource_type='note'：返回 {id, type, title, content}；仅当存在且归属 user_id 返回，否则 None；
    - 其他类型返回 None。
    """
    if not isinstance(resource_id, int) or resource_id < 1 or resource_id > MAX_INT64:
        return None

    if resource_type == "file":
        rec = repository.get_file_by_id(user_id, resource_id)
        if rec is None:
            return None
        content = (rec.summary or "").strip()
        if not content:
            chunks = repository.list_chunks(user_id, "file", resource_id)
            content = chunks[0].content if chunks else ""
        return {
            "id": rec.id,
            "type": "file",
            "title": rec.title,
            "content": content,
            "parse_status": rec.parse_status,
        }

    if resource_type == "note":
        note = repository.get_note_by_id(user_id, resource_id)
        if note is None:
            return None
        return {
            "id": note.id,
            "type": "note",
            "title": note.title,
            "content": note.content_md,
        }

    return None


def update_note(user_id, note_id, payload):
    """BRN-06：编辑笔记 / 自动草稿（后续版本）。"""
    raise NotImplementedError("brain.update_note 待实现（BRN-06）")


def chat(user_id, payload):
    """BRN-04：基于本人资料问答（后续版本）。"""
    raise NotImplementedError("brain.chat 待实现（BRN-04）")
