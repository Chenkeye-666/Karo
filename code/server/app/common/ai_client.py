"""轻量公共 AI 客户端（供 twin TWN-03 与 solve SLV-03 共用）。

特性：
- 零第三方 HTTP 依赖，基于标准库 urllib.request 兼容所有 OpenAI 格式接口（DeepSeek / 通义 / OpenAI 等）；
- 配置统一从 current_app.config 读取（LLM_API_KEY / LLM_BASE_URL / LLM_MODEL / LLM_TIMEOUT_SECONDS / AI_DAILY_QUOTA_PER_USER）；
- LLM_API_KEY 为空时自动降级为可控多片 mock 流式输出，方便本地开发、前端联调与 CI 测试；
- 内置单用户每日调用额度防刷（按服务端 UTC 日计数，防伪造 X-Client-Timezone 绕过，并自动淘汰过期日期键）。
"""

from datetime import datetime, timezone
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
from app.common.streaming import STREAM_INTERRUPTED_CODE, STREAM_INTERRUPTED_MESSAGE

logger = logging.getLogger(__name__)

DEFAULT_MOCK_REPLY = "我收到你的问题了，我们先拆开一步一步来看。"
_QUOTA_LOCK = threading.Lock()
_DAILY_QUOTA_STORE: dict[tuple[int, str], int] = {}
_LAST_PRUNED_DAY: str = ""


class AIClientError(ApiError):
    """上游模型调用超时、网络异常或响应异常。"""

    def __init__(self, message=STREAM_INTERRUPTED_MESSAGE, code=STREAM_INTERRUPTED_CODE, status=502):
        super().__init__(code=code, message=message, status=status)


def clear_quota_store():
    """测试专用：清空进程内每日额度计数。"""
    global _LAST_PRUNED_DAY
    with _QUOTA_LOCK:
        _DAILY_QUOTA_STORE.clear()
        _LAST_PRUNED_DAY = ""


def _today_utc_key() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def check_and_consume_quota(user_id: int, client_tz=None) -> int:
    """校验并扣减单用户当日 AI 调用额度（按服务端 UTC 日计数）；超限抛 429 AI_QUOTA_EXCEEDED。"""
    global _LAST_PRUNED_DAY
    del client_tz  # 限额按服务端 UTC 日统计，拒绝客户端时区头绕过额度
    limit = int(current_app.config.get("AI_DAILY_QUOTA_PER_USER", 100))
    if limit <= 0:
        return 0
    today = _today_utc_key()
    key = (int(user_id), today)
    with _QUOTA_LOCK:
        if _LAST_PRUNED_DAY != today:
            stale_keys = [k for k in _DAILY_QUOTA_STORE if k[1] < today]
            for stale in stale_keys:
                _DAILY_QUOTA_STORE.pop(stale, None)
            _LAST_PRUNED_DAY = today
        used = _DAILY_QUOTA_STORE.get(key, 0)
        if used >= limit:
            raise ApiError("AI_QUOTA_EXCEEDED", "今日 AI 调用次数已达上限，明天再来吧", 429)
        _DAILY_QUOTA_STORE[key] = used + 1
        return used + 1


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

    - 若传入 user_id，调用本函数时会**立即**校验并扣减当日额度（确保超限在流开始前返回 HTTP 429）；
    - 若配置中 LLM_API_KEY 为空，则降级为多片 mock 流式输出（支持传字符串或无参 callable 作为 mock_reply）。
    """
    if user_id is not None:
        check_and_consume_quota(user_id, client_tz=client_tz)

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
