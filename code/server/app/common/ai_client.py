"""轻量公共 AI 客户端（供 twin TWN-03 与 solve SLV-03 共用）。

特性：
- 零第三方 HTTP 依赖，基于标准库 urllib.request 兼容所有 OpenAI 格式接口（DeepSeek / 通义 / OpenAI 等）；
- 配置统一从 current_app.config 读取（LLM_API_KEY / LLM_BASE_URL / LLM_MODEL / LLM_TIMEOUT_SECONDS / AI_DAILY_QUOTA_PER_USER）；
- LLM_API_KEY 为空时自动降级为可控多片 mock 流式输出，方便本地开发、前端联调与 CI 测试；
- 内置单用户每日调用额度防刷（V0.1 进程内计数，后续多 worker 部署再迁 Redis/DB）。
"""

from datetime import datetime, timezone
import json
import threading
import urllib.error
import urllib.request

from flask import current_app

from app.common.errors import ApiError
from app.common.streaming import STREAM_INTERRUPTED_CODE, STREAM_INTERRUPTED_MESSAGE

DEFAULT_MOCK_REPLY = "我收到你的问题了，我们先拆开一步一步来看。"
_QUOTA_LOCK = threading.Lock()
_DAILY_QUOTA_STORE: dict[tuple[int, str], int] = {}


class AIClientError(ApiError):
    """上游模型调用超时、网络异常或响应异常。"""

    def __init__(self, message=STREAM_INTERRUPTED_MESSAGE, code=STREAM_INTERRUPTED_CODE, status=502):
        super().__init__(code=code, message=message, status=status)


def clear_quota_store():
    """测试专用：清空进程内每日额度计数。"""
    with _QUOTA_LOCK:
        _DAILY_QUOTA_STORE.clear()


def _today_key(client_tz=None) -> str:
    now = datetime.now(timezone.utc)
    if client_tz is not None:
        now = now.astimezone(client_tz)
    return now.date().isoformat()


def check_and_consume_quota(user_id: int, client_tz=None) -> int:
    """校验并扣减单用户当日 AI 调用额度；超限抛 429 AI_QUOTA_EXCEEDED。"""
    limit = int(current_app.config.get("AI_DAILY_QUOTA_PER_USER", 100))
    if limit <= 0:
        return 0
    key = (int(user_id), _today_key(client_tz))
    with _QUOTA_LOCK:
        used = _DAILY_QUOTA_STORE.get(key, 0)
        if used >= limit:
            raise ApiError("AI_QUOTA_EXCEEDED", "今日 AI 调用次数已达上限，明天再来吧", 429)
        _DAILY_QUOTA_STORE[key] = used + 1
        return used + 1


def _iter_mock_chunks(text: str, chunk_size: int = 8):
    """将 mock 回复按定长切成多段非空文本，模拟真实流式增量输出。"""
    content = (text or DEFAULT_MOCK_REPLY).strip() or DEFAULT_MOCK_REPLY
    for i in range(0, len(content), chunk_size):
        piece = content[i : i + chunk_size]
        if piece:
            yield piece


def _iter_openai_sse_chunks(url: str, api_key: str, payload: dict, timeout: float):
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
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[len("data:") :].strip()
                if data_str == "[DONE]":
                    break
                try:
                    event = json.loads(data_str)
                except json.JSONDecodeError as exc:
                    raise AIClientError() from exc
                choices = event.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                content = delta.get("content")
                if content:
                    yield content
    except AIClientError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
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

    if not api_key:
        text = mock_reply() if callable(mock_reply) else mock_reply
        return _iter_mock_chunks(text, chunk_size=chunk_size)

    payload = {
        "model": chosen_model,
        "messages": messages,
        "stream": True,
        "temperature": temperature,
    }
    if max_tokens is not None:
        payload["max_tokens"] = int(max_tokens)

    return _iter_openai_sse_chunks(f"{base_url}/chat/completions", api_key, payload, chosen_timeout)


def complete_chat(messages: list[dict], **kwargs) -> str:
    """非流式便捷封装：拼接 stream_chat 所有增量并返回完整文本。"""
    return "".join(stream_chat(messages, **kwargs))
