"""brain 服务层：实现 W4 7 个端点（BRN-01/02/03/05）及供 palace PLS-03/04 调用的只读归属校验。"""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
from pathlib import Path
import re
import xml.etree.ElementTree as ET
import zipfile

from flask import current_app
from sqlalchemy.exc import IntegrityError

from app.common import storage
from app.common.errors import ApiError
from app.extensions import db
from app.modules.account import service as account_service
from app.modules.brain import repository
from app.modules.brain.models import utcnow_naive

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
_PARSE_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="brain-parse")


def _split_chunks(text: str, chunk_size: int = CHUNK_SIZE) -> list[str]:
    """将纯文本规范空白并按固定长度切成非空切片列表。"""
    normalized = re.sub(r"\r\n?", "\n", text or "").strip()
    if not normalized:
        return []
    chunks = []
    for i in range(0, len(normalized), chunk_size):
        piece = normalized[i : i + chunk_size].strip()
        if piece:
            chunks.append(piece)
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


def _extract_docx_text(raw_bytes: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
        if "word/document.xml" not in zf.namelist():
            raise ValueError("无效的 docx 文件：缺少 word/document.xml")
        xml_bytes = zf.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    paragraphs = []
    for elem in root.iter():
        if elem.tag.endswith("}p") or elem.tag == "p":
            texts = [t.text for t in elem.iter() if (t.tag.endswith("}t") or t.tag == "t") and t.text]
            line = "".join(texts).strip()
            if line:
                paragraphs.append(line)
    return "\n".join(paragraphs)


def _extract_pdf_text(raw_bytes: bytes) -> str:
    if not raw_bytes.startswith(b"%PDF-"):
        raise ValueError("无效的 PDF 文件头")
    # 轻量提取未压缩 PDF 文本串，无法直接提取时由上层生成结构化摘要，不引入重型 C 依赖
    decoded = raw_bytes.decode("latin-1", errors="ignore")
    parts = re.findall(r"\(([^()\\]{2,200})\)", decoded)
    readable = [p.strip() for p in parts if sum(ch.isprintable() for ch in p) >= len(p) * 0.8]
    return " ".join(readable).strip()


def _extract_file_content(title: str, file_type: str, ext: str, raw_bytes: bytes) -> tuple[str, list[str]]:
    """按文件类型抽取文本并生成 (summary, chunks)。解析损坏文件抛 ValueError 交由上层标 failed。"""
    size_bytes = len(raw_bytes)
    fallback_text = f"{file_type.upper()} 资料《{title}》（{size_bytes} 字节），已入库可关联记忆宫殿复习。"

    if file_type == "txt":
        text = _decode_text(raw_bytes).strip()
        chunks = _split_chunks(text) or [fallback_text]
        return _make_summary(text, fallback_text), chunks

    if file_type == "word":
        if ext == ".docx":
            text = _extract_docx_text(raw_bytes)
            chunks = _split_chunks(text) or [fallback_text]
            return _make_summary(text, fallback_text), chunks
        # 旧版二进制 .doc 无重型解析器，保留基础摘要切片
        return _make_summary("", fallback_text), [fallback_text]

    if file_type == "pdf":
        text = _extract_pdf_text(raw_bytes)
        chunks = _split_chunks(text) or [fallback_text]
        return _make_summary(text, fallback_text), chunks

    if file_type == "image":
        is_png = raw_bytes.startswith(b"\x89PNG\r\n\x1a\n")
        is_jpg = raw_bytes.startswith(b"\xff\xd8\xff")
        if not (is_png or is_jpg):
            raise ValueError("无效的图片文件头（仅支持 PNG/JPEG）")
        return _make_summary("", fallback_text), [fallback_text]

    raise ValueError(f"不支持的文件类型：{file_type}")


def _parse_and_persist(user_id: int, file_id: int, title: str, file_type: str, ext: str, raw_bytes: bytes) -> None:
    """执行解析并写回 brain_chunk + 更新 brain_file.parse_status（ok / failed）。"""
    rec = repository.get_file_by_id(user_id, file_id)
    if rec is None:
        return
    try:
        summary, chunks = _extract_file_content(title, file_type, ext, raw_bytes)
        repository.replace_chunks(user_id, "file", file_id, chunks)
        rec.summary = summary
        rec.parse_status = "ok"
        db.session.commit()
    except Exception:
        db.session.rollback()
        rec = repository.get_file_by_id(user_id, file_id)
        if rec is not None:
            rec.parse_status = "failed"
            db.session.commit()


def _run_parse_in_app_context(app, user_id: int, file_id: int, title: str, file_type: str, ext: str, raw_bytes: bytes) -> None:
    with app.app_context():
        try:
            _parse_and_persist(user_id, file_id, title, file_type, ext, raw_bytes)
        finally:
            db.session.remove()


def _normalize_title(filename: str) -> str:
    base = Path(filename or "").name.strip() or "未命名资料"
    if len(base) > 128:
        stem = Path(base).stem[: 128 - len(Path(base).suffix)]
        base = f"{stem}{Path(base).suffix}"
    return base


def upload_file(user_id: int, file_storage, payload: dict) -> dict:
    """BRN-01：上传学习资料（白名单 ≤20MB + SHA256 去重 + 失败可重试 + 异步解析切片）。"""
    account_service.get_portrait_snapshot(user_id)

    if file_storage is None or not getattr(file_storage, "filename", ""):
        raise ApiError("VALIDATION_ERROR", "请上传有效的 file 文件", 422)

    filename = str(file_storage.filename).strip()
    ext = Path(filename).suffix.lower()
    file_type = EXT_TO_FILE_TYPE.get(ext)
    if file_type is None:
        raise ApiError("VALIDATION_ERROR", "仅支持 pdf、png、jpg、jpeg、doc、docx、txt 格式", 422)

    max_bytes = int(current_app.config.get("BRAIN_MAX_FILE_BYTES", 20 * 1024 * 1024))
    raw_bytes = file_storage.read(max_bytes + 1)
    if not raw_bytes:
        raise ApiError("VALIDATION_ERROR", "上传文件内容不能为空", 422)
    if len(raw_bytes) > max_bytes:
        raise ApiError("FILE_TOO_LARGE", "文件大小不能超过 20MB", 413)

    file_hash = hashlib.sha256(raw_bytes).hexdigest()
    title = _normalize_title(filename)
    subject_tag = payload.get("subject_tag") or ""

    existing = repository.get_file_by_hash(user_id, file_hash)
    if existing is not None:
        if existing.parse_status != "failed":
            raise ApiError("FILE_DUPLICATE", "该文件已上传，无需重复上传", 409)
        # 解析失败的文件允许重新上传触发重试
        oss_url = storage.save_bytes(user_id, filename, raw_bytes, namespace="brain")
        old_url = existing.oss_url
        existing.title = title
        existing.oss_url = oss_url
        existing.subject_tag = subject_tag or existing.subject_tag
        existing.parse_status = "parsing"
        existing.summary = ""
        db.session.commit()
        if old_url and old_url != oss_url:
            storage.delete_stored_file(old_url)
        rec = existing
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
            )
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            storage.delete_stored_file(oss_url)
            raise ApiError("FILE_DUPLICATE", "该文件已上传，无需重复上传", 409) from None

    if current_app.config.get("BRAIN_ASYNC_PARSE", True):
        app_obj = current_app._get_current_object()
        _PARSE_EXECUTOR.submit(_run_parse_in_app_context, app_obj, user_id, rec.id, title, file_type, ext, raw_bytes)
        return rec.to_dict()

    _parse_and_persist(user_id, rec.id, title, file_type, ext, raw_bytes)
    refreshed = repository.get_file_by_id(user_id, rec.id)
    return (refreshed or rec).to_dict()


def list_files(user_id: int, params: dict) -> dict:
    """BRN-05：按关键词 / 文件类型 / 科目标签筛选分页返回本人文件。"""
    account_service.get_portrait_snapshot(user_id)
    items, total = repository.list_brain_files(
        user_id,
        keyword=params.get("keyword"),
        file_type=params.get("file_type"),
        subject_tag=params.get("subject_tag"),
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
    account_service.get_portrait_snapshot(user_id)
    rec = repository.get_file_by_id(user_id, file_id)
    if rec is None:
        raise ApiError("NOT_FOUND", "文件不存在或不属于当前用户", 404)
    chunks = repository.list_chunks(user_id, "file", file_id)
    data = rec.to_dict()
    data["chunks"] = [c.to_dict() for c in chunks]
    return data


def create_note(user_id: int, payload: dict) -> dict:
    """BRN-02：创建 Markdown 笔记并同步写入切片（≤2 万字）。"""
    account_service.get_portrait_snapshot(user_id)
    now = utcnow_naive()
    note = repository.create_brain_note(
        user_id,
        title=payload["title"],
        content_md=payload["content_md"],
        tags=payload.get("tags") or [],
        now=now,
    )
    chunks = _split_chunks(payload["content_md"])
    if chunks:
        repository.replace_chunks(user_id, "note", note.id, chunks, now=now)
    db.session.commit()
    return note.to_dict()


def get_note(user_id: int, note_id: int) -> dict:
    """BRN-02：读取本人 Markdown 笔记详情（越权或不存在 404）。"""
    account_service.get_portrait_snapshot(user_id)
    note = repository.get_note_by_id(user_id, note_id)
    if note is None:
        raise ApiError("NOT_FOUND", "笔记不存在或不属于当前用户", 404)
    return note.to_dict()


def create_diary(user_id: int, payload: dict) -> dict:
    """BRN-03：写学习日记（同日允许记录多篇）。"""
    account_service.get_portrait_snapshot(user_id)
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
    account_service.get_portrait_snapshot(user_id)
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
