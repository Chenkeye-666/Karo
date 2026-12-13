"""轻量文件存储抽象（本地 uploads/ 与后续 OSS/COS 一键切换，供 brain BRN-01 及后续上传复用）。"""

from pathlib import Path
import re
import uuid

from flask import current_app

_SAFE_NAMESPACE_RE = re.compile(r"^[a-z0-9_-]{1,32}$")


def _safe_ext(filename: str) -> str:
    ext = Path(filename or "").suffix.lower().lstrip(".")
    cleaned = "".join(ch for ch in ext if ch.isalnum())
    return cleaned[:12]


def _safe_namespace(namespace: str) -> str:
    ns = str(namespace or "").strip().lower()
    if not _SAFE_NAMESPACE_RE.fullmatch(ns):
        raise ValueError(f"非法存储命名空间：{namespace}")
    return ns


def _resolve_local_path(url: str) -> Path | None:
    if not url or not url.startswith("/uploads/"):
        return None
    rel = url[len("/uploads/") :]
    upload_root = Path(current_app.config["UPLOAD_DIR"]).resolve()
    target = (upload_root / rel).resolve()
    try:
        target.relative_to(upload_root)
    except ValueError:
        return None
    return target


def save_bytes(user_id: int, filename: str, data: bytes, *, namespace: str = "brain") -> str:
    """保存二进制文件内容并返回存储路径/URL（本地模式落盘到 UPLOAD_DIR/<namespace>/<user_id>/）。"""
    backend = str(current_app.config.get("STORAGE_BACKEND", "local") or "local").strip().lower()
    if backend != "local":
        raise NotImplementedError(f"暂未接入存储后端：{backend}")

    safe_ns = _safe_namespace(namespace)
    upload_root = Path(current_app.config["UPLOAD_DIR"])
    ext = _safe_ext(filename)
    key_name = f"{uuid.uuid4().hex}.{ext}" if ext else uuid.uuid4().hex
    target_dir = upload_root / safe_ns / str(int(user_id))
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = target_dir / key_name
    target_path.write_bytes(data)
    return f"/uploads/{safe_ns}/{int(user_id)}/{key_name}"


def read_stored_bytes(url: str) -> bytes:
    """读取本地已存储文件字节（防路径穿越）。"""
    backend = str(current_app.config.get("STORAGE_BACKEND", "local") or "local").strip().lower()
    if backend != "local":
        raise NotImplementedError(f"暂未接入存储后端：{backend}")
    target = _resolve_local_path(url)
    if target is None or not target.is_file():
        raise FileNotFoundError(f"存储文件不存在：{url}")
    return target.read_bytes()


def delete_stored_file(url: str) -> None:
    """删除本地已存储文件（忽略不存在或越界路径）。"""
    backend = str(current_app.config.get("STORAGE_BACKEND", "local") or "local").strip().lower()
    if backend != "local":
        return
    target = _resolve_local_path(url)
    if target is not None and target.is_file():
        target.unlink(missing_ok=True)
