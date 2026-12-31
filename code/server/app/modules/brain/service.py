"""brain 服务层：实现全部 16 个端点（BRN-01~06 / BRN-08）及供 palace PLS-03/04 调用的只读归属校验。"""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta, timezone
import hashlib
import io
import logging
from pathlib import Path
import re
import threading
import xml.etree.ElementTree as ET
import zipfile

from flask import current_app
from pypdf import PdfReader
from pypdf.errors import FileNotDecryptedError, PdfReadError, PdfStreamError
from sqlalchemy.exc import IntegrityError

from app.common import ai_client, storage
from app.common.errors import ApiError
from app.common.response import iso_utc
from app.common.streaming import ndjson_delta, ndjson_done
from app.common.subjects import DEFAULT_SUBJECT_TAG, normalize_subject_filter, normalize_subject_tag
from app.extensions import db
from app.modules.account import service as account_service
from app.modules.brain import rag, repository, sm2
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

CHUNK_SIZE = rag.DEFAULT_CHUNK_SIZE
CHUNK_OVERLAP = rag.DEFAULT_CHUNK_OVERLAP
SUMMARY_MAX_LEN = 200
MAX_INT64 = (1 << 63) - 1
DEFAULT_MAX_DOCX_XML_BYTES = 10 * 1024 * 1024
DEFAULT_MAX_CHUNKS = rag.DEFAULT_MAX_CHUNKS
DEFAULT_MAX_PDF_PAGES = 200
DOCX_MAX_XML_ELEMENTS = 200_000
DOCX_READ_CHUNK_BYTES = 64 * 1024
OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
BRAIN_CHAT_MAX_TOKENS = 1024
BRAIN_IMAGE_OCR_PROMPT = (
    "请准确提取这张学习资料图片中的全部文字、标题、要点与数学公式（公式可用简洁 LaTeX 表示），"
    "保持原有段落结构，不要额外扩写或臆造图片中未出现的内容。"
)

_PARSE_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="brain-parse")
_PARSE_QUEUE_SLOTS = threading.BoundedSemaphore(16)


def _split_chunks(
    text: str,
    chunk_size: int = CHUNK_SIZE,
    max_chunks: int | None = None,
    chunk_overlap: int = CHUNK_OVERLAP,
) -> list[str]:
    """段落/标题优先 + 450 字块长 / 80 字重叠滑动切片（带上限保护防大文件写爆切片表）。"""
    return rag.split_semantic_chunks(
        text,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        max_chunks=max_chunks,
    )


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


def _extract_legacy_pdf_literals(raw_bytes: bytes) -> str:
    """极简无 xref 明文 PDF 括号串兜底（仅用于兼容含 %%EOF 的极简明文文本流样本）。"""
    decoded = raw_bytes.decode("latin-1", errors="ignore")
    parts = re.findall(r"\(([^()\\]{2,200})\)", decoded)
    readable = [p.strip() for p in parts if sum(ch.isprintable() for ch in p) >= len(p) * 0.8]
    return " ".join(readable).strip()


def _extract_pdf_text(raw_bytes: bytes, *, max_pages: int = DEFAULT_MAX_PDF_PAGES) -> str:
    """使用 pypdf 真实解析压缩中文/多页 PDF；加密或损坏 PDF 抛 ValueError 交由上层标 failed。"""
    if not raw_bytes.startswith(b"%PDF-"):
        raise ValueError("无效的 PDF 文件头")

    try:
        reader = PdfReader(io.BytesIO(raw_bytes), strict=False)
        if reader.is_encrypted:
            try:
                decrypted = reader.decrypt("")
            except Exception as exc:
                raise ValueError("PDF 已加密，无法解析") from exc
            if not decrypted:
                raise ValueError("PDF 已加密，无法解析")

        pages = reader.pages[:max_pages] if max_pages > 0 else reader.pages
        if not pages:
            raise ValueError("PDF 缺少有效页面")

        page_texts = []
        for page in pages:
            extracted = (page.extract_text() or "").strip()
            if extracted:
                page_texts.append(extracted)
        return "\n\n".join(page_texts).strip()
    except FileNotDecryptedError as exc:
        raise ValueError("PDF 已加密，无法解析") from exc
    except ValueError as exc:
        if "加密" in str(exc):
            raise
        if b"/Encrypt" not in raw_bytes and b"%%EOF" in raw_bytes:
            legacy = _extract_legacy_pdf_literals(raw_bytes)
            if legacy:
                return legacy
        raise ValueError("PDF 文件损坏或无法解析") from exc
    except (PdfReadError, PdfStreamError, KeyError, IndexError, TypeError) as exc:
        if b"/Encrypt" not in raw_bytes and b"%%EOF" in raw_bytes:
            legacy = _extract_legacy_pdf_literals(raw_bytes)
            if legacy:
                return legacy
        raise ValueError("PDF 文件损坏或无法解析") from exc


def _extract_image_text(
    raw_bytes: bytes,
    ext: str,
    *,
    user_id: int | None,
    fallback_text: str,
) -> tuple[str, str]:
    """校验图片魔数并调用公共 ai_client.vision_extract 抽取文字；额度超限/超 10MB 优雅降级保留归档。"""
    if ext == ".png":
        if not raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("无效的 PNG 图片文件头")
        mime_type = "image/png"
    elif ext in (".jpg", ".jpeg"):
        if not raw_bytes.startswith(b"\xff\xd8\xff"):
            raise ValueError("无效的 JPEG 图片文件头")
        mime_type = "image/jpeg"
    else:
        raise ValueError(f"不支持的图片后缀：{ext}")

    try:
        extracted = ai_client.vision_extract(
            raw_bytes,
            mime_type=mime_type,
            prompt=BRAIN_IMAGE_OCR_PROMPT,
            user_id=user_id,
            mock_reply=fallback_text,
        )
        return extracted.strip(), fallback_text
    except ai_client.AIClientError as exc:
        # 上游视觉模型临时失败 → 抛 ValueError 标记 failed，允许用户稍后重传重试 OCR
        raise ValueError("图片 OCR 服务暂时不可用，请稍后重试") from exc
    except ApiError as exc:
        if exc.code == "AI_QUOTA_EXCEEDED":
            logger.warning("brain image OCR quota exceeded, keeping archive fallback: user_id=%s", user_id)
            return "", f"{fallback_text}（今日识图额度已用完，已保留原图归档）"
        if exc.code == "FILE_TOO_LARGE":
            logger.warning("brain image exceeds vision size limit, keeping archive fallback: user_id=%s", user_id)
            return "", f"{fallback_text}（图片超过识图体积上限，已保留原图归档）"
        raise ValueError(exc.message) from exc


def _extract_file_content(
    title: str,
    file_type: str,
    ext: str,
    raw_bytes: bytes,
    *,
    user_id: int | None = None,
    max_xml_bytes: int = DEFAULT_MAX_DOCX_XML_BYTES,
    max_chunks: int = DEFAULT_MAX_CHUNKS,
    max_pdf_pages: int = DEFAULT_MAX_PDF_PAGES,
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
        text = _extract_pdf_text(raw_bytes, max_pages=max_pdf_pages)
        chunks = _split_chunks(text, max_chunks=max_chunks) or [fallback_text]
        return _make_summary(text, fallback_text), chunks

    if file_type == "image":
        text, effective_fallback = _extract_image_text(
            raw_bytes, ext, user_id=user_id, fallback_text=fallback_text
        )
        chunks = _split_chunks(text, max_chunks=max_chunks) or [effective_fallback]
        return _make_summary(text, effective_fallback), chunks

    raise ValueError(f"不支持的文件类型：{file_type}")


def _parse_and_persist(user_id: int, file_id: int, title: str, file_type: str, ext: str, oss_url: str) -> None:
    """从存储读取文件执行解析并写回 brain_chunk + 更新 brain_file.parse_status（ok / failed）。

    在进入耗时的 PDF/视觉 OCR 解析前先释放 DB 连接，避免长耗时 I/O 占用连接池。
    """
    rec = repository.get_file_by_id(user_id, file_id)
    if rec is None:
        return
    max_xml_bytes = int(current_app.config.get("BRAIN_MAX_DOCX_XML_BYTES", DEFAULT_MAX_DOCX_XML_BYTES))
    max_chunks = int(current_app.config.get("BRAIN_MAX_CHUNKS", DEFAULT_MAX_CHUNKS))
    max_pdf_pages = int(current_app.config.get("BRAIN_MAX_PDF_PAGES", DEFAULT_MAX_PDF_PAGES))
    db.session.remove()

    try:
        raw_bytes = storage.read_stored_bytes(oss_url)
        summary, chunks = _extract_file_content(
            title,
            file_type,
            ext,
            raw_bytes,
            user_id=user_id,
            max_xml_bytes=max_xml_bytes,
            max_chunks=max_chunks,
            max_pdf_pages=max_pdf_pages,
        )
        rec = repository.get_file_by_id(user_id, file_id)
        if rec is None or rec.oss_url != oss_url or rec.parse_status != "parsing":
            return
        repository.replace_chunks(user_id, "file", file_id, chunks)
        rec.summary = summary
        rec.parse_status = "ok"
        db.session.commit()
    except (ValueError, zipfile.BadZipFile, ET.ParseError) as exc:
        logger.warning("brain file parse rejected: user_id=%s file_id=%s reason=%s", user_id, file_id, exc)
        db.session.rollback()
        try:
            rec = repository.get_file_by_id(user_id, file_id)
            if rec is not None and rec.oss_url == oss_url and rec.parse_status == "parsing":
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
            if rec is not None and rec.oss_url == oss_url and rec.parse_status == "parsing":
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


def _unlink_palace_resource(user_id: int, resource_type: str, resource_id: int) -> None:
    """跨模块联动解绑记忆宫殿关联物品（延迟导入避免与 palace/service.py 循环依赖）。"""
    from app.modules.palace import service as palace_service

    unlink_fn = getattr(palace_service, "unlink_by_resource", None)
    if callable(unlink_fn):
        unlink_fn(user_id, resource_type, resource_id)


def delete_file(user_id: int, file_id: int) -> dict:
    """BRN-06：软删本人文件、物理清理切片、改写 hash 防重传 409、联动解绑宫殿物品并在提交后清理存储对象。"""
    account_service.ensure_active_user(user_id)
    if file_id < 1 or file_id > MAX_INT64:
        raise ApiError("NOT_FOUND", "文件不存在或不属于当前用户", 404)

    try:
        # 锁行后再读取 oss_url / hash，防止与并发失败重试上传竞态导致新落盘文件成孤儿
        rec = repository.get_file_by_id(user_id, file_id, for_update=True)
        if rec is None:
            db.session.rollback()
            raise ApiError("NOT_FOUND", "文件不存在或不属于当前用户", 404)

        old_oss_url = rec.oss_url
        deleted_hash = f"deleted:{rec.id}:{(rec.hash or '')[:32]}"[:64]
        now = utcnow_naive()
        deleted = repository.soft_delete_brain_file(user_id, file_id, deleted_hash=deleted_hash, now=now)
        if not deleted:
            db.session.rollback()
            raise ApiError("NOT_FOUND", "文件不存在或不属于当前用户", 404)
        repository.delete_chunks(user_id, "file", file_id)
        db.session.flush()
        _unlink_palace_resource(user_id, "file", file_id)
        db.session.commit()
    except ApiError:
        raise
    except Exception:
        db.session.rollback()
        raise

    if old_oss_url:
        try:
            storage.delete_stored_file(old_oss_url)
        except Exception:
            logger.warning("brain delete stored file failed: user_id=%s file_id=%s", user_id, file_id, exc_info=True)
    return {}


def list_notes(user_id: int, params: dict) -> dict:
    """BRN-02：按关键词 / 标签筛选分页返回本人未删笔记列表（updated_at DESC, id DESC）。"""
    account_service.ensure_active_user(user_id)
    items, total = repository.list_brain_notes(
        user_id,
        keyword=params.get("keyword"),
        tag=params.get("tag"),
        page=params["page"],
        page_size=params["page_size"],
    )
    return {
        "items": [note.to_list_dict(_make_summary(note.content_md, note.title)) for note in items],
        "total": total,
        "page": params["page"],
    }


def update_note(user_id: int, note_id: int, payload: dict) -> dict:
    """BRN-06：编辑 Markdown 笔记（支持 version 乐观锁冲突 409、正文变更同步重切片）。"""
    account_service.ensure_active_user(user_id)
    if note_id < 1 or note_id > MAX_INT64:
        raise ApiError("NOT_FOUND", "笔记不存在或不属于当前用户", 404)

    note = repository.get_note_by_id(user_id, note_id)
    if note is None:
        raise ApiError("NOT_FOUND", "笔记不存在或不属于当前用户", 404)

    expected_version = payload.get("version")
    if expected_version is not None and int(note.version) != int(expected_version):
        raise ApiError("NOTE_VERSION_CONFLICT", "笔记已在其他位置更新，请刷新后重试", 409)

    update_fields = {k: payload[k] for k in ("title", "content_md", "tags") if k in payload}
    now = utcnow_naive()
    try:
        updated = repository.update_brain_note(
            user_id,
            note_id,
            update_fields,
            expected_version=expected_version,
            now=now,
        )
        if not updated:
            db.session.rollback()
            latest = repository.get_note_by_id(user_id, note_id)
            if latest is None:
                raise ApiError("NOT_FOUND", "笔记不存在或不属于当前用户", 404)
            raise ApiError("NOTE_VERSION_CONFLICT", "笔记已在其他位置更新，请刷新后重试", 409)

        if "content_md" in update_fields:
            max_chunks = int(current_app.config.get("BRAIN_MAX_CHUNKS", DEFAULT_MAX_CHUNKS))
            chunks = _split_chunks(update_fields["content_md"], max_chunks=max_chunks)
            repository.replace_chunks(user_id, "note", note_id, chunks, now=now)

        # 仍在 UPDATE 行锁保护内重读并序列化，避免提交后被并发删除导致已成功的 PATCH 误报 404
        db.session.expire(note)
        refreshed = repository.get_note_by_id(user_id, note_id)
        if refreshed is None:
            db.session.rollback()
            raise ApiError("NOT_FOUND", "笔记不存在或不属于当前用户", 404)
        result = refreshed.to_dict()
        db.session.commit()
    except ApiError:
        raise
    except Exception:
        db.session.rollback()
        raise

    return result


def delete_note(user_id: int, note_id: int) -> dict:
    """BRN-06：软删本人笔记、物理清理切片并联动解绑宫殿物品。"""
    account_service.ensure_active_user(user_id)
    if note_id < 1 or note_id > MAX_INT64:
        raise ApiError("NOT_FOUND", "笔记不存在或不属于当前用户", 404)

    note = repository.get_note_by_id(user_id, note_id)
    if note is None:
        raise ApiError("NOT_FOUND", "笔记不存在或不属于当前用户", 404)

    now = utcnow_naive()
    try:
        deleted = repository.soft_delete_brain_note(user_id, note_id, now=now)
        if not deleted:
            db.session.rollback()
            raise ApiError("NOT_FOUND", "笔记不存在或不属于当前用户", 404)
        repository.delete_chunks(user_id, "note", note_id)
        db.session.flush()
        _unlink_palace_resource(user_id, "note", note_id)
        db.session.commit()
    except ApiError:
        raise
    except Exception:
        db.session.rollback()
        raise

    return {}


def stream_chat_events(user_id: int, payload: dict, client_tz=None):
    """BRN-04：基于本人资料的带引用 NDJSON 流式 RAG 问答。

    - 严禁跨用户检索；仅检索本人有效笔记与 parse_status='ok' 的文件切片；
    - 检索完成后立即释放 DB 连接，绝不跨流式持有连接池；
    - 零命中短路：不调大模型、不扣 AI 日配额，直接流式返回确定性未找到提示与 citations: []；
    - 命中后将 Top-6 切片包裹 <reference> 标签防提示词注入，末帧 done.data 回 {answer, citations}。
    """
    account_service.ensure_active_user(user_id)
    question = payload["question"]
    scope = payload["scope"]

    candidates = repository.list_rag_candidate_chunks(user_id, scope=scope)
    db.session.remove()

    hits = rag.bm25_rank(question, candidates, top_k=rag.RAG_TOP_K)
    if not hits:
        def _no_hit_events():
            for i in range(0, len(rag.NO_HIT_ANSWER), 12):
                piece = rag.NO_HIT_ANSWER[i : i + 12]
                if piece:
                    yield ndjson_delta(piece)
            yield ndjson_done({"answer": rag.NO_HIT_ANSWER, "citations": []})

        return _no_hit_events()

    citations = [
        {
            "source_type": hit["source_type"],
            "source_id": hit["source_id"],
            "title": hit["title"],
            "seq": hit["seq"],
            "snippet": hit["snippet"],
        }
        for hit in hits
    ]
    llm_messages = rag.build_rag_messages(question, hits)
    mock_reply = rag.build_rag_mock_answer(question, hits)

    chunk_iter = ai_client.stream_chat(
        llm_messages,
        user_id=user_id,
        client_tz=client_tz,
        mock_reply=mock_reply,
        temperature=0.3,
        max_tokens=BRAIN_CHAT_MAX_TOKENS,
    )

    def _rag_events():
        collected = []
        for delta in chunk_iter:
            if not delta:
                continue
            collected.append(delta)
            yield ndjson_delta(delta)

        full_answer = "".join(collected).strip()
        if not full_answer:
            raise ai_client.AIClientError()
        yield ndjson_done({"answer": full_answer, "citations": citations})

    return _rag_events()


def chat(user_id, payload, client_tz=None):
    """BRN-04 便捷别名：返回 NDJSON 事件流生成器。"""
    return stream_chat_events(user_id, payload, client_tz=client_tz)


def create_flashcard(user_id: int, payload: dict) -> dict:
    """BRN-08：创建 SM-2 复习闪卡（关联 file/note 时强校验本人归属与未软删状态）。"""
    account_service.ensure_active_user(user_id)
    source_type = payload["source_type"]
    source_id = payload.get("source_id")

    if source_type == "file":
        if repository.get_file_by_id(user_id, source_id) is None:
            raise ApiError("NOT_FOUND", "关联文件不存在或不属于当前用户", 404)
    elif source_type == "note":
        if repository.get_note_by_id(user_id, source_id) is None:
            raise ApiError("NOT_FOUND", "关联笔记不存在或不属于当前用户", 404)

    card = repository.create_brain_flashcard(
        user_id,
        front=payload["front"],
        back=payload["back"],
        source_type=source_type,
        source_id=source_id,
        subject_tag=payload["subject_tag"],
        now=utcnow_naive(),
    )
    db.session.commit()
    return card.to_dict()


def _to_utc_naive(dt):
    if dt is None:
        return utcnow_naive()
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def list_flashcards(user_id: int, params: dict, *, now_utc=None) -> dict:
    """BRN-08：闪卡分页列表与今日待复习队列（含 due_count 汇总）。"""
    account_service.ensure_active_user(user_id)
    now = _to_utc_naive(now_utc)
    items, total, due_count = repository.list_brain_flashcards(
        user_id,
        due_only=bool(params.get("due_only")),
        subject_tag=normalize_subject_filter(params.get("subject_tag")),
        now=now,
        page=params["page"],
        page_size=params["page_size"],
    )
    return {
        "items": [card.to_dict() for card in items],
        "total": total,
        "due_count": due_count,
        "page": params["page"],
    }


def review_flashcard(user_id: int, card_id: int, payload: dict, *, now_utc=None) -> dict:
    """BRN-08：提交 SM-2 闪卡复习评分（FOR UPDATE 锁行更新防并发双击覆盖，支持可选条件写冲突返回 409）。"""
    account_service.ensure_active_user(user_id)
    if card_id < 1 or card_id > MAX_INT64:
        raise ApiError("NOT_FOUND", "闪卡不存在或不属于当前用户", 404)

    now = _to_utc_naive(now_utc)
    try:
        card = repository.get_flashcard_by_id(user_id, card_id, for_update=True)
        if card is None:
            db.session.rollback()
            raise ApiError("NOT_FOUND", "闪卡不存在或不属于当前用户", 404)

        if "expected_repetitions" in payload and int(card.repetitions) != int(payload["expected_repetitions"]):
            db.session.rollback()
            raise ApiError("FLASHCARD_REVIEW_CONFLICT", "该闪卡复习进度已更新，请刷新队列后重试", 409)

        if "expected_last_review_at" in payload:
            expected_iso = iso_utc(payload["expected_last_review_at"])
            actual_iso = iso_utc(card.last_review_at)
            if actual_iso != expected_iso:
                db.session.rollback()
                raise ApiError("FLASHCARD_REVIEW_CONFLICT", "该闪卡复习进度已更新，请刷新队列后重试", 409)

        next_state = sm2.schedule_next_review(
            payload["quality"],
            repetitions=card.repetitions,
            interval_days=card.interval_days,
            ease_factor_x100=card.ease_factor,
            now_utc=now,
        )
        card.repetitions = next_state.repetitions
        card.interval_days = next_state.interval_days
        card.ease_factor = next_state.ease_factor_x100
        card.due_at = next_state.due_at
        card.last_review_at = now
        card.updated_at = now
        db.session.flush()
        result = card.to_dict()
        db.session.commit()
    except ApiError:
        raise
    except Exception:
        db.session.rollback()
        raise

    return result


def delete_flashcard(user_id: int, card_id: int) -> dict:
    """BRN-08：原子软删本人闪卡（越权/不存在 404，成功固定返回 {}）。"""
    account_service.ensure_active_user(user_id)
    if card_id < 1 or card_id > MAX_INT64:
        raise ApiError("NOT_FOUND", "闪卡不存在或不属于当前用户", 404)
    deleted = repository.soft_delete_brain_flashcard(user_id, card_id, now=utcnow_naive())
    if not deleted:
        db.session.rollback()
        raise ApiError("NOT_FOUND", "闪卡不存在或不属于当前用户", 404)
    db.session.commit()
    return {}


def export_user_data(user_id: int) -> dict:
    """供 account ACC-08 只读导出本人智脑未软删数据（纯 dict，绝不触发写库）。"""
    files, files_total = repository.list_brain_files(user_id, page=1, page_size=500)
    notes, notes_total = repository.list_brain_notes(user_id, page=1, page_size=500)
    diaries, diaries_total = repository.list_brain_diaries(user_id, page=1, page_size=500)
    flashcards, cards_total, _ = repository.list_brain_flashcards(user_id, page=1, page_size=500)
    return {
        "files": [f.to_dict() for f in files],
        "notes": [n.to_dict() for n in notes],
        "diaries": [d.to_dict() for d in diaries],
        "flashcards": [c.to_dict() for c in flashcards],
        "truncated": (
            files_total > len(files)
            or notes_total > len(notes)
            or diaries_total > len(diaries)
            or cards_total > len(flashcards)
        ),
    }
