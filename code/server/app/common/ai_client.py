"""轻量公共 AI 客户端（供 twin TWN-03、solve SLV-01/03/07 与 brain BRN-01/04 共用）。

特性：
- 零第三方 HTTP 依赖，基于标准库 urllib.request 兼容所有 OpenAI 格式接口（DeepSeek / 通义 / OpenAI 等）；
- 文本流式（stream_chat / complete_chat）与多模态视觉识图（vision_extract）统一收口；
- 配置统一从 current_app.config 读取（LLM_* / VISION_* / AI_DAILY_QUOTA_PER_USER / OCR_DAILY_QUOTA_PER_USER）；
- 无 API Key 时自动降级为可控本地 mock 输出，方便本地开发、前端联调与 CI 测试；
- 单用户每日调用额度按服务端 UTC 日 + scope('llm'|'ocr') 持久化到 ai_daily_quota 表，
  通过原子条件 UPDATE 防止多 worker 并发超卖，并拒绝客户端伪造 X-Client-Timezone 绕过限流。
"""

import base64
from datetime import datetime, timedelta, timezone
import http.client
import json
import logging
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from flask import current_app, has_app_context
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.common.errors import ApiError
from app.common.streaming import STREAM_INTERRUPTED_CODE, STREAM_INTERRUPTED_MESSAGE
from app.extensions import db

logger = logging.getLogger(__name__)

DEFAULT_MOCK_REPLY = "我收到你的问题了，我们先拆开一步一步来看。"
DEFAULT_VISION_MOCK_REPLY = "【本地识图占位】当前未配置视觉模型密钥，请核对或补充文本后继续。"

QUOTA_SCOPE_LLM = "llm"
QUOTA_SCOPE_OCR = "ocr"
VALID_QUOTA_SCOPES = frozenset({QUOTA_SCOPE_LLM, QUOTA_SCOPE_OCR})
QUOTA_RETENTION_DAYS = 7

VISION_ALLOWED_MIME_TYPES = {
    "image/png": "image/png",
    "image/jpeg": "image/jpeg",
    "image/jpg": "image/jpeg",
}
VISION_ALLOWED_DETAILS = frozenset({"low", "high", "auto"})
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_JPEG_MAGIC = b"\xff\xd8\xff"

_QUOTA_LOCK = threading.Lock()
_DAILY_QUOTA_STORE: dict[tuple[int, str, str], int] = {}
_LAST_PRUNED_DAY: str = ""


class AIClientError(ApiError):
    """上游模型调用超时、网络异常或响应异常。"""

    def __init__(self, message=STREAM_INTERRUPTED_MESSAGE, code=STREAM_INTERRUPTED_CODE, status=502):
        super().__init__(code=code, message=message, status=status)


def clear_quota_store():
    """测试专用：清空进程内兜底计数与当前库中的 ai_daily_quota 记录。"""
    global _LAST_PRUNED_DAY
    with _QUOTA_LOCK:
        _DAILY_QUOTA_STORE.clear()
        _LAST_PRUNED_DAY = ""
    if has_app_context():
        try:
            with db.engine.begin() as conn:
                conn.execute(text("DELETE FROM ai_daily_quota"))
        except SQLAlchemyError:
            pass


def _today_utc_key() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _cutoff_utc_key() -> str:
    return (datetime.now(timezone.utc).date() - timedelta(days=QUOTA_RETENTION_DAYS)).isoformat()


def _quota_limit_for_scope(scope: str, explicit_limit: int | None) -> int:
    if explicit_limit is not None:
        return int(explicit_limit)
    if scope == QUOTA_SCOPE_OCR:
        return int(current_app.config.get("OCR_DAILY_QUOTA_PER_USER", 30))
    return int(current_app.config.get("AI_DAILY_QUOTA_PER_USER", 100))


def _quota_exceeded_error(scope: str) -> ApiError:
    if scope == QUOTA_SCOPE_OCR:
        return ApiError("AI_QUOTA_EXCEEDED", "今日识图次数已达上限，明天再来吧", 429)
    return ApiError("AI_QUOTA_EXCEEDED", "今日 AI 调用次数已达上限，明天再来吧", 429)


def _is_sqlite_memory_db() -> bool:
    uri = str(current_app.config.get("SQLALCHEMY_DATABASE_URI") or "").strip().lower()
    return uri in ("sqlite:///:memory:", "sqlite://")


def _consume_quota_memory(user_id: int, today: str, scope: str, limit: int) -> int:
    """无 Flask app 上下文时的纯内存兜底扣减。"""
    global _LAST_PRUNED_DAY
    key = (int(user_id), today, scope)
    with _QUOTA_LOCK:
        if _LAST_PRUNED_DAY != today:
            stale_keys = [k for k in _DAILY_QUOTA_STORE if k[1] < today]
            for stale in stale_keys:
                _DAILY_QUOTA_STORE.pop(stale, None)
            _LAST_PRUNED_DAY = today
        used = _DAILY_QUOTA_STORE.get(key, 0)
        if used >= limit:
            raise _quota_exceeded_error(scope)
        _DAILY_QUOTA_STORE[key] = used + 1
        return used + 1


def _utc_now_str() -> str:
    """格式化 UTC DATETIME(3) 字符串，兼容 MySQL/SQLite 且避免 Python 3.12 sqlite3 datetime 弃用告警。"""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def _exec_quota_atomic(conn, *, user_id: int, today: str, scope: str, limit: int, now_str: str) -> int:
    """在单次短事务内原子扣减 ai_daily_quota（MySQL InnoDB 行锁 / SQLite 写锁，免疫并发超卖）。"""
    global _LAST_PRUNED_DAY
    insert_verb = "INSERT OR IGNORE" if conn.dialect.name == "sqlite" else "INSERT IGNORE"
    params = {"uid": int(user_id), "day": today, "scope": scope, "limit": int(limit), "now": now_str}
    conn.execute(
        text(
            f"{insert_verb} INTO ai_daily_quota (user_id, quota_date, scope, used_count, updated_at) "
            "VALUES (:uid, :day, :scope, 0, :now)"
        ),
        params,
    )
    updated = conn.execute(
        text(
            "UPDATE ai_daily_quota "
            "SET used_count = used_count + 1, updated_at = :now "
            "WHERE user_id = :uid AND quota_date = :day AND scope = :scope AND used_count < :limit"
        ),
        params,
    )
    if (updated.rowcount or 0) == 0:
        raise _quota_exceeded_error(scope)

    used = conn.execute(
        text(
            "SELECT used_count FROM ai_daily_quota "
            "WHERE user_id = :uid AND quota_date = :day AND scope = :scope"
        ),
        params,
    ).scalar()

    should_prune = False
    with _QUOTA_LOCK:
        if _LAST_PRUNED_DAY != today:
            _LAST_PRUNED_DAY = today
            should_prune = True
    if should_prune:
        conn.execute(
            text("DELETE FROM ai_daily_quota WHERE quota_date < :cutoff"),
            {"cutoff": _cutoff_utc_key()},
        )
    return int(used or 1)


def check_and_consume_quota(
    user_id: int,
    client_tz=None,
    *,
    scope: str = QUOTA_SCOPE_LLM,
    limit: int | None = None,
) -> int:
    """校验并扣减单用户当日 AI 调用额度（按服务端 UTC 日 + scope 持久化计数）；超限抛 429 AI_QUOTA_EXCEEDED。"""
    del client_tz  # 限额按服务端 UTC 日统计，拒绝客户端时区头绕过额度
    norm_scope = (scope or QUOTA_SCOPE_LLM).strip().lower()
    if norm_scope not in VALID_QUOTA_SCOPES:
        raise ValueError(f"不支持的 AI 配额作用域：{scope!r}")

    today = _today_utc_key()
    if not has_app_context():
        effective_limit = int(limit) if limit is not None else (30 if norm_scope == QUOTA_SCOPE_OCR else 100)
        if effective_limit <= 0:
            return 0
        return _consume_quota_memory(user_id, today, norm_scope, effective_limit)

    effective_limit = _quota_limit_for_scope(norm_scope, limit)
    if effective_limit <= 0:
        return 0

    now_str = _utc_now_str()

    # SQLite :memory: 使用 StaticPool 单连接；若调用方 db.session 处于活跃事务需避免嵌套 begin 冲突
    if _is_sqlite_memory_db():
        sess = db.session()
        if sess.in_transaction():
            has_dirty = bool(sess.new or sess.dirty or sess.deleted)
            if has_dirty:
                return _exec_quota_atomic(
                    sess.connection(),
                    user_id=user_id,
                    today=today,
                    scope=norm_scope,
                    limit=effective_limit,
                    now_str=now_str,
                )
            # 仅只读事务（例如前面刚调过 ensure_active_user）：安全释放读快照后再启独立短事务
            sess.rollback()

    with db.engine.begin() as conn:
        return _exec_quota_atomic(
            conn,
            user_id=user_id,
            today=today,
            scope=norm_scope,
            limit=effective_limit,
            now_str=now_str,
        )


def _validate_base_url(base_url: str) -> str:
    parsed = urllib.parse.urlparse(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        logger.warning("invalid LLM_BASE_URL rejected: scheme=%s", parsed.scheme)
        raise AIClientError()
    return base_url.rstrip("/")


def _iter_mock_chunks(text: str, chunk_size: int = 8):
    """将 mock 回复按定长切成多段非空文本，模拟真实流式增量输出。"""
    content = (text or DEFAULT_MOCK_REPLY).strip() or DEFAULT_MOCK_REPLY
    for i in range(0, len(content), chunk_size):
        piece = content[i : i + chunk_size]
        if piece:
            yield piece


def _iter_openai_sse_chunks(url: str, api_key: str, payload: dict, timeout: float, max_stream_seconds: float):
    """请求 OpenAI 兼容 /chat/completions 流式接口，逐片 yield 文本增量。"""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    deadline = time.monotonic() + max(float(max_stream_seconds or 120), float(timeout))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for raw_line in resp:
                if time.monotonic() > deadline:
                    logger.warning("upstream LLM stream exceeded max deadline (%.1fs)", max_stream_seconds)
                    raise AIClientError()
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[len("data:") :].strip()
                if data_str == "[DONE]":
                    break
                try:
                    event = json.loads(data_str)
                except json.JSONDecodeError as exc:
                    logger.warning("upstream LLM returned malformed SSE JSON")
                    raise AIClientError() from exc
                if not isinstance(event, dict):
                    logger.warning("upstream LLM returned non-dict SSE payload: %s", type(event).__name__)
                    raise AIClientError()
                choices = event.get("choices") or []
                if not isinstance(choices, list) or not choices:
                    continue
                first_choice = choices[0] if isinstance(choices[0], dict) else {}
                delta = first_choice.get("delta") or {}
                if not isinstance(delta, dict):
                    continue
                content = delta.get("content")
                if isinstance(content, str) and content:
                    yield content
    except AIClientError:
        raise
    except urllib.error.HTTPError as exc:
        logger.warning("upstream LLM HTTP error: status=%s", exc.code)
        raise AIClientError() from exc
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
        logger.warning("upstream LLM transport error: %s: %s", type(exc).__name__, exc)
        raise AIClientError() from exc


def _extract_message_content(raw_content) -> str:
    """兼容提取 OpenAI 响应中的 message.content（支持纯字符串或分段列表）。"""
    if isinstance(raw_content, str):
        return raw_content.strip()
    if isinstance(raw_content, list):
        parts = []
        for item in raw_content:
            if isinstance(item, str) and item:
                parts.append(item)
            elif isinstance(item, dict):
                piece = item.get("text")
                if isinstance(piece, str) and piece:
                    parts.append(piece)
        return "".join(parts).strip()
    return ""


def _post_openai_chat_json(url: str, api_key: str, payload: dict, timeout: float) -> str:
    """请求 OpenAI 兼容 /chat/completions 非流式接口并返回提取后的文本（日志绝不输出密钥或图片原文）。"""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw_body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        logger.warning("upstream vision LLM HTTP error: status=%s", exc.code)
        raise AIClientError("识图服务暂时不可用，请重试") from None
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
        logger.warning("upstream vision LLM transport error: %s", type(exc).__name__)
        raise AIClientError("识图服务暂时不可用，请重试") from None

    try:
        data = json.loads(raw_body)
    except json.JSONDecodeError:
        logger.warning("upstream vision LLM returned malformed JSON")
        raise AIClientError("识图服务响应异常，请重试") from None

    if not isinstance(data, dict):
        logger.warning("upstream vision LLM returned non-dict JSON: %s", type(data).__name__)
        raise AIClientError("识图服务响应异常，请重试")

    choices = data.get("choices") or []
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        logger.warning("upstream vision LLM returned empty choices")
        raise AIClientError("识图服务未返回有效结果，请重试")

    message = choices[0].get("message") or {}
    if not isinstance(message, dict):
        raise AIClientError("识图服务未返回有效结果，请重试")

    extracted = _extract_message_content(message.get("content"))
    if not extracted:
        logger.warning("upstream vision LLM returned empty content")
        raise AIClientError("识图服务未识别到有效内容，请重试")
    return extracted


def stream_chat(
    messages: list[dict],
    *,
    user_id: int | None = None,
    client_tz=None,
    mock_reply=None,
    model: str | None = None,
    temperature: float = 0.7,
    max_tokens: int | None = None,
    timeout: float | None = None,
    chunk_size: int = 8,
):
    """流式调用 LLM，返回逐片文本迭代器。

    - 若传入 user_id，调用本函数时会**立即**校验并扣减当日 llm 额度（确保超限在流开始前返回 HTTP 429）；
    - 若配置中 LLM_API_KEY 为空，则降级为多片 mock 流式输出（支持传字符串或无参 callable 作为 mock_reply）。
    """
    if user_id is not None:
        check_and_consume_quota(user_id, client_tz=client_tz, scope=QUOTA_SCOPE_LLM)

    api_key = str(current_app.config.get("LLM_API_KEY", "") or "").strip()
    base_url = str(current_app.config.get("LLM_BASE_URL", "https://api.deepseek.com/v1") or "").rstrip("/")
    chosen_model = model or str(current_app.config.get("LLM_MODEL", "deepseek-chat") or "deepseek-chat")
    chosen_timeout = float(timeout if timeout is not None else current_app.config.get("LLM_TIMEOUT_SECONDS", 30))
    max_stream_seconds = float(current_app.config.get("LLM_STREAM_MAX_SECONDS", 120))

    if not api_key:
        text = mock_reply() if callable(mock_reply) else mock_reply
        return _iter_mock_chunks(text, chunk_size=chunk_size)

    safe_base = _validate_base_url(base_url)
    payload = {
        "model": chosen_model,
        "messages": messages,
        "stream": True,
        "temperature": temperature,
    }
    if max_tokens is not None:
        payload["max_tokens"] = int(max_tokens)

    return _iter_openai_sse_chunks(
        f"{safe_base}/chat/completions",
        api_key,
        payload,
        chosen_timeout,
        max_stream_seconds,
    )


def complete_chat(messages: list[dict], **kwargs) -> str:
    """非流式便捷封装：拼接 stream_chat 所有增量并返回完整文本。"""
    return "".join(stream_chat(messages, **kwargs))


def vision_extract(
    image_bytes: bytes,
    *,
    mime_type: str,
    prompt: str,
    system_prompt: str | None = None,
    user_id: int | None = None,
    client_tz=None,
    mock_reply=None,
    model: str | None = None,
    temperature: float = 0.1,
    max_tokens: int = 2048,
    timeout: float | None = None,
    detail: str = "high",
) -> str:
    """公共多模态视觉识图封装（供 SLV-01 拍照识题与 BRN-01 图片资料抽字共用）。

    - 先校验图片字节、大小上限、MIME 与文件头魔数、prompt 与 detail，非法直接报 422/413 且绝不扣减配额；
    - 校验通过后若传入 user_id，扣减独立 scope='ocr' 日配额（OCR_DAILY_QUOTA_PER_USER），不挤占对话/解题额度；
    - VISION_API_KEY 与 LLM_API_KEY 均为空时降级返回 mock_reply；
    - 通过 data URI base64 直传 OpenAI 兼容多模态 /chat/completions，不对外暴露本地 uploads/ 目录。
    """
    if not isinstance(image_bytes, (bytes, bytearray)) or not image_bytes:
        raise ApiError("VALIDATION_ERROR", "图片内容不能为空", 422)
    raw = bytes(image_bytes)

    max_image_bytes = int(current_app.config.get("VISION_MAX_IMAGE_BYTES", 10 * 1024 * 1024))
    if max_image_bytes > 0 and len(raw) > max_image_bytes:
        raise ApiError("FILE_TOO_LARGE", "图片大小超过识图上限", 413)

    norm_mime = VISION_ALLOWED_MIME_TYPES.get(str(mime_type or "").strip().lower())
    if not norm_mime:
        raise ApiError("VALIDATION_ERROR", "仅支持 PNG 或 JPEG 图片识图", 422)
    if norm_mime == "image/png" and not raw.startswith(_PNG_MAGIC):
        raise ApiError("VALIDATION_ERROR", "无效的 PNG 图片文件头", 422)
    if norm_mime == "image/jpeg" and not raw.startswith(_JPEG_MAGIC):
        raise ApiError("VALIDATION_ERROR", "无效的 JPEG 图片文件头", 422)

    clean_prompt = prompt.strip() if isinstance(prompt, str) else ""
    if not clean_prompt:
        raise ApiError("VALIDATION_ERROR", "识图提示词不能为空", 422)

    norm_detail = str(detail or "high").strip().lower()
    if norm_detail not in VISION_ALLOWED_DETAILS:
        raise ApiError("VALIDATION_ERROR", "识图清晰度参数非法", 422)

    if user_id is not None:
        check_and_consume_quota(user_id, client_tz=client_tz, scope=QUOTA_SCOPE_OCR)

    explicit_vision_key = str(current_app.config.get("VISION_API_KEY") or "").strip()
    explicit_vision_model = (model or "").strip() or str(current_app.config.get("VISION_MODEL") or "").strip()
    fallback_llm_key = str(current_app.config.get("LLM_API_KEY") or "").strip()

    # 仅在显式配置了视觉密钥或视觉模型名时才发多模态请求，避免在仅配置纯文本 LLM_API_KEY（如 DeepSeek）时把图片发往纯文本接口报 400
    if not explicit_vision_key and not explicit_vision_model:
        api_key = ""
    else:
        api_key = explicit_vision_key or fallback_llm_key

    if not api_key:
        fallback = mock_reply() if callable(mock_reply) else mock_reply
        return (str(fallback).strip() if fallback else "") or DEFAULT_VISION_MOCK_REPLY

    base_url = str(
        current_app.config.get("VISION_BASE_URL")
        or current_app.config.get("LLM_BASE_URL")
        or "https://api.deepseek.com/v1"
    ).strip()
    safe_base = _validate_base_url(base_url)

    chosen_model = (
        explicit_vision_model
        or str(current_app.config.get("LLM_MODEL") or "deepseek-chat").strip()
    )
    chosen_timeout = float(
        timeout if timeout is not None else current_app.config.get("VISION_TIMEOUT_SECONDS", 45)
    )

    b64_image = base64.b64encode(raw).decode("ascii")
    data_uri = f"data:{norm_mime};base64,{b64_image}"
    messages = []
    clean_sys = system_prompt.strip() if isinstance(system_prompt, str) else ""
    if clean_sys:
        messages.append({"role": "system", "content": clean_sys})
    messages.append(
        {
            "role": "user",
            "content": [
                {"type": "text", "text": clean_prompt},
                {"type": "image_url", "image_url": {"url": data_uri, "detail": norm_detail}},
            ],
        }
    )

    payload = {
        "model": chosen_model,
        "messages": messages,
        "stream": False,
        "temperature": float(temperature),
    }
    if max_tokens is not None:
        payload["max_tokens"] = int(max_tokens)

    return _post_openai_chat_json(f"{safe_base}/chat/completions", api_key, payload, chosen_timeout)
