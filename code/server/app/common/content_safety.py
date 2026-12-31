"""可插拔微信内容安全审核底座（V1.0 生产上架加固，零第三方依赖）。

默认 CONTENT_SAFETY_ENABLED=False（开发/内测直通）；正式上架前在生产 .env 打开
CONTENT_SAFETY_ENABLED=True 并配置 WX_APPID/WX_APPSECRET 即可自动对接微信
wxa/msg_sec_check（version=2）。日志绝不记录 WX_APPSECRET、access_token 或用户原文。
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


def clear_token_cache() -> None:
    """测试专用：清空进程内微信 access_token 缓存。"""
    with _TOKEN_LOCK:
        _TOKEN_CACHE.update({"token": "", "expires_at": 0.0, "appid": ""})


def _fetch_access_token(base_url: str, appid: str, secret: str, timeout: float) -> str:
    now = time.monotonic()
    with _TOKEN_LOCK:
        cached = str(_TOKEN_CACHE.get("token") or "")
        if cached and _TOKEN_CACHE.get("appid") == appid and float(_TOKEN_CACHE.get("expires_at") or 0) > now + 60:
            return cached

    qs = urllib.parse.urlencode({"grant_type": "client_credential", "appid": appid, "secret": secret})
    url = f"{base_url.rstrip('/')}/cgi-bin/token?{qs}"
    req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    token = str(data.get("access_token") or "").strip()
    expires_in = int(data.get("expires_in") or 7200)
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


def check_text_safety(text: str, *, openid: str = "", scene: int = 2) -> dict:
    """文本内容安全检查：关闭时直通；开启时调微信 msg_sec_check，命中风险抛 422 VALIDATION_ERROR。"""
    if not bool(current_app.config.get("CONTENT_SAFETY_ENABLED", False)):
        return {"allowed": True, "provider": "disabled", "label": 100}

    cleaned = (text or "").strip()
    if not cleaned:
        return {"allowed": True, "provider": "empty", "label": 100}

    appid = str(current_app.config.get("WX_APPID") or "").strip()
    secret = str(current_app.config.get("WX_APPSECRET") or "").strip()
    if not appid or not secret:
        return _fail_policy("missing_wx_credentials")

    base_url = str(current_app.config.get("WX_API_BASE_URL") or "https://api.weixin.qq.com").rstrip("/")
    timeout = float(current_app.config.get("CONTENT_SAFETY_TIMEOUT_SECONDS", 5.0))

    try:
        token = _fetch_access_token(base_url, appid, secret, timeout)
        url = f"{base_url}/wxa/msg_sec_check?{urllib.parse.urlencode({'access_token': token})}"
        payload = {
            "version": 2,
            "scene": int(scene) if int(scene) in (1, 2, 3, 4) else 2,
            "content": cleaned[:_MAX_CHECK_CHARS],
        }
        if openid:
            payload["openid"] = str(openid).strip()[:64]
        req = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError, ValueError, RuntimeError) as exc:
        return _fail_policy(type(exc).__name__)

    if not isinstance(data, dict) or int(data.get("errcode") or 0) != 0:
        return _fail_policy(f"errcode_{data.get('errcode') if isinstance(data, dict) else 'invalid'}")

    result = data.get("result") if isinstance(data.get("result"), dict) else {}
    suggest = str(result.get("suggest") or "pass").strip().lower()
    label = int(result.get("label") or 100)
    if suggest in ("risky", "review"):
        raise ApiError("VALIDATION_ERROR", "提交内容未通过安全合规审核，请调整表述后重试", 422)
    return {"allowed": True, "provider": "wechat", "label": label}
