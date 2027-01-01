"""可插拔微信内容安全审核底座（V1.0 生产上架加固，零第三方依赖）。

默认 CONTENT_SAFETY_ENABLED=False（开发/内测直通）；正式上架前在生产 .env 打开
CONTENT_SAFETY_ENABLED=True 并配置 WX_APPID/WX_APPSECRET 即可自动对接微信
wxa/msg_sec_check：
- 传入有效 openid 时自动走 v2 接口（version=2 + scene + openid）；
- 未传 openid（如手机号登录用户）自动降级 v1 接口（仅 content，命中 errcode=87014 拦截 422）；
- 遇 access_token 失效（errcode 40001/42001/40014）自动清缓存重拉重试一次；
- 超 2500 字文本按片循环校验防止尾部绕过；
- 严格校验 WX_API_BASE_URL 仅允许 http/https，日志绝不记录密钥、token 或用户原文。
"""

import http.client
import json
import logging
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from flask import current_app

from app.common.errors import ApiError

logger = logging.getLogger(__name__)

_TOKEN_LOCK = threading.Lock()
_TOKEN_CACHE: dict[str, object] = {"token": "", "expires_at": 0.0, "appid": ""}
_MAX_CHECK_CHARS = 2500
_MAX_CHECK_CHUNKS = 8
_INVALID_TOKEN_ERRCODES = frozenset({40001, 42001, 40014})
_RISKY_CONTENT_ERRCODE = 87014


def clear_token_cache() -> None:
    """清空进程内微信 access_token 缓存（测试或 token 提前失效刷新使用）。"""
    with _TOKEN_LOCK:
        _TOKEN_CACHE.update({"token": "", "expires_at": 0.0, "appid": ""})


def _validate_wx_base_url(base_url: str) -> str:
    parsed = urllib.parse.urlparse(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("invalid_wx_base_url")
    return base_url.rstrip("/")


def _safe_int(value, default: int | None = None) -> int | None:
    if isinstance(value, bool) or value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _fetch_access_token(base_url: str, appid: str, secret: str, timeout: float) -> str:
    now = time.monotonic()
    with _TOKEN_LOCK:
        cached = str(_TOKEN_CACHE.get("token") or "")
        if cached and _TOKEN_CACHE.get("appid") == appid and float(_TOKEN_CACHE.get("expires_at") or 0) > now + 60:
            return cached

    qs = urllib.parse.urlencode({"grant_type": "client_credential", "appid": appid, "secret": secret})
    url = f"{base_url}/cgi-bin/token?{qs}"
    req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    if not isinstance(data, dict):
        raise ValueError("wechat_token_non_dict")
    token = str(data.get("access_token") or "").strip()
    expires_in = _safe_int(data.get("expires_in"), 7200) or 7200
    if not token:
        raise RuntimeError(f"wechat token errcode={data.get('errcode')}")

    with _TOKEN_LOCK:
        _TOKEN_CACHE.update({"token": token, "expires_at": now + max(120, expires_in), "appid": appid})
    return token


def _fail_policy(reason: str) -> dict:
    fail_open = bool(current_app.config.get("CONTENT_SAFETY_FAIL_OPEN", True))
    logger.warning("content safety check degraded: reason=%s fail_open=%s", reason, fail_open)
    if fail_open:
        return {"allowed": True, "provider": "fail_open", "label": 0}
    raise ApiError("INTERNAL_ERROR", "内容安全校验暂时不可用，请稍后重试", 500)


def _post_sec_check(base_url: str, token: str, payload: dict, timeout: float) -> dict:
    url = f"{base_url}/wxa/msg_sec_check?{urllib.parse.urlencode({'access_token': token})}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    if not isinstance(data, dict):
        raise ValueError("wechat_check_non_dict")
    return data


def _split_chunks(text: str) -> list[str]:
    chunks = []
    for idx in range(0, len(text), _MAX_CHECK_CHARS):
        if len(chunks) >= _MAX_CHECK_CHUNKS:
            break
        piece = text[idx : idx + _MAX_CHECK_CHARS].strip()
        if piece:
            chunks.append(piece)
    return chunks


def check_text_safety(text: str, *, openid: str = "", scene: int = 2) -> dict:
    """文本内容安全检查：关闭时直通；开启时分片调微信 msg_sec_check，命中风险抛 422 VALIDATION_ERROR。"""
    if not bool(current_app.config.get("CONTENT_SAFETY_ENABLED", False)):
        return {"allowed": True, "provider": "disabled", "label": 100}

    cleaned = (text or "").strip()
    if not cleaned:
        return {"allowed": True, "provider": "empty", "label": 100}

    appid = str(current_app.config.get("WX_APPID") or "").strip()
    secret = str(current_app.config.get("WX_APPSECRET") or "").strip()
    if not appid or not secret:
        return _fail_policy("missing_wx_credentials")

    raw_base_url = str(current_app.config.get("WX_API_BASE_URL") or "https://api.weixin.qq.com").strip()
    try:
        base_url = _validate_wx_base_url(raw_base_url)
        timeout = float(current_app.config.get("CONTENT_SAFETY_TIMEOUT_SECONDS", 5.0))
    except (ValueError, TypeError) as exc:
        return _fail_policy(type(exc).__name__)

    safe_openid = str(openid or "").strip()[:64]
    raw_scene = _safe_int(scene, 2)
    safe_scene = raw_scene if raw_scene in (1, 2, 3, 4) else 2
    chunks = _split_chunks(cleaned)
    last_label = 100

    for chunk in chunks:
        if safe_openid:
            payload = {"version": 2, "scene": safe_scene, "openid": safe_openid, "content": chunk}
        else:
            # 微信 v2 强制要求 openid；无 openid（如手机号登录用户）自动走 v1 格式
            payload = {"content": chunk}

        data = None
        for attempt in range(2):
            try:
                token = _fetch_access_token(base_url, appid, secret, timeout)
                data = _post_sec_check(base_url, token, payload, timeout)
                errcode = _safe_int(data.get("errcode"), None)
            except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError, ValueError, TypeError, RuntimeError) as exc:
                return _fail_policy(type(exc).__name__)

            if errcode is None:
                return _fail_policy("invalid_errcode")
            if errcode in _INVALID_TOKEN_ERRCODES and attempt == 0:
                clear_token_cache()
                continue
            break

        if errcode == _RISKY_CONTENT_ERRCODE:
            raise ApiError("VALIDATION_ERROR", "提交内容未通过安全合规审核，请调整表述后重试", 422)
        if errcode != 0:
            return _fail_policy(f"errcode_{errcode}")

        result = data.get("result") if isinstance(data.get("result"), dict) else {}
        suggest = str(result.get("suggest") or "pass").strip().lower()
        parsed_label = _safe_int(result.get("label"), 100)
        last_label = 100 if parsed_label is None else parsed_label
        if suggest in ("risky", "review"):
            raise ApiError("VALIDATION_ERROR", "提交内容未通过安全合规审核，请调整表述后重试", 422)

    return {"allowed": True, "provider": "wechat", "label": last_label}
