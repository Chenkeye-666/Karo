from datetime import datetime, timedelta, timezone
from functools import wraps

import jwt
from flask import current_app, g, request

from app.common.errors import ApiError


def _parse_optional_positive_int(payload: dict, key: str) -> int | None:
    if key not in payload or payload[key] is None:
        return None
    val = payload[key]
    if isinstance(val, bool) or not isinstance(val, int) or val <= 0:
        raise ValueError(f"invalid claim {key}")
    return val


def create_token(user_id, *, device_pk: int | None = None, device_token_version: int | None = None):
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "iat": now,
        "exp": now + timedelta(seconds=current_app.config["JWT_TTL_SECONDS"]),
    }
    if device_pk is not None:
        payload["did"] = int(device_pk)
    if device_token_version is not None:
        payload["dv"] = int(device_token_version)
    return jwt.encode(payload, current_app.config["SECRET_KEY"], algorithm="HS256")


def auth_required(view):
    """从 Authorization: Bearer <token> 取 userId 与可选设备会话标识，业务层只认 g.user_id。"""

    @wraps(view)
    def wrapper(*args, **kwargs):
        header = request.headers.get("Authorization", "")
        token = header[7:].strip() if header.startswith("Bearer ") else ""
        if not token:
            raise ApiError("UNAUTHORIZED", "缺少登录态", 401)
        try:
            payload = jwt.decode(
                token,
                current_app.config["SECRET_KEY"],
                algorithms=["HS256"],
                options={"require": ["exp", "iat", "sub"]},
            )
            g.user_id = int(payload["sub"])
            g.device_pk = _parse_optional_positive_int(payload, "did")
            g.device_token_version = _parse_optional_positive_int(payload, "dv")
        except (jwt.PyJWTError, KeyError, ValueError):
            raise ApiError("UNAUTHORIZED", "登录态无效或已过期", 401) from None
        return view(*args, **kwargs)

    return wrapper
