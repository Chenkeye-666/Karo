"""轻量文件存储抽象（本地 uploads/ 与后续 OSS/COS 一键切换，供 brain BRN-01 及后续上传复用）。"""

from pathlib import Path
import uuid

from flask import current_app


def _safe_ext(filename: str) -> str:
    ext = Path(filename or "").suffix.lower().lstrip(".")
    cleaned = "".join(ch for ch in ext if ch.isalnum())
    return cleaned[:12]


def save_bytes(user_id: int, filename: str, data: bytes, *, namespace: str = "brain") -> str:
    """保存二进制文件内容并返回存储路径/URL（本地模式落盘到 UPLOAD_DIR/<namespace>/<user_id>/）。"""
    backend = str(current_app.config.get("STORAGE_BACKEND", "local") or "local").strip().lower()
    if backend != "local":
        raise NotImplementedError(f"暂未接入存储后端：{backend}")

    upload_root = Path(current_app.config["UPLOAD_DIR"])
    ext = _safe_ext(filename)
    key_name = f"{uuid.uuid4().hex}.{ext}" if ext else uuid.uuid4().hex
    target_dir = upload_root / namespace / str(int(user_id))
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = target_dir / key_name
    target_path.write_bytes(data)
    return f"/uploads/{namespace}/{int(user_id)}/{key_name}"


def delete_stored_file(url: str) -> None:
    """删除本地已存储文件（忽略不存在的文件）。"""
    if not url or not url.startswith("/uploads/"):
        return
    backend = str(current_app.config.get("STORAGE_BACKEND", "local") or "local").strip().lower()
    if backend != "local":
        return
    rel = url[len("/uploads/") :]
    upload_root = Path(current_app.config["UPLOAD_DIR"]).resolve()
    target = (upload_root / rel).resolve()
    try:
        target.relative_to(upload_root)
    except ValueError:
        return
    if target.is_file():
        target.unlink(missing_ok=True)
