"""公共 UTF-8 NDJSON 流式响应层（供 twin TWN-03 与 solve SLV-03 共用）。

协议约定（见 code/contracts/api.md）：
- 响应头：Content-Type: application/x-ndjson; charset=utf-8、Cache-Control: no-cache、X-Accel-Buffering: no
- 每行一条完整 UTF-8 JSON（以 \\n 结尾）：
  - 增量：{"type":"delta","text":"新增文字"}
  - 完成：{"type":"done","data":{...}}（落库 commit 成功后发且仅发 1 次）
  - 失败：首行发出前抛 ApiError/ValidationError 走标准 HTTP 错误 JSON；
          流开始后异常发一行 {"error":{"code":"STREAM_INTERRUPTED","message":"生成中断，请重试"}} 后关闭。
"""

import json

from flask import Response, current_app, stream_with_context

from app.common.errors import ApiError

NDJSON_MIMETYPE = "application/x-ndjson; charset=utf-8"
STREAM_INTERRUPTED_CODE = "STREAM_INTERRUPTED"
STREAM_INTERRUPTED_MESSAGE = "生成中断，请重试"


def ndjson_line(payload: dict) -> str:
    """将单条事件字典序列化为一行 UTF-8 NDJSON（不转义中文，带结尾换行）。"""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"


def ndjson_delta(text: str) -> dict:
    """构造增量文本帧。"""
    return {"type": "delta", "text": text}


def ndjson_done(data: dict) -> dict:
    """构造成功结束帧（服务端落库成功后仅发一次）。"""
    return {"type": "done", "data": data}


def ndjson_error(code: str = STREAM_INTERRUPTED_CODE, message: str = STREAM_INTERRUPTED_MESSAGE) -> dict:
    """构造流中途错误帧。"""
    return {"error": {"code": code, "message": message}}


def _encode_event(event) -> tuple[str, bool]:
    """校验并序列化事件，返回 (line_str, is_done)。"""
    if not isinstance(event, dict):
        raise TypeError("NDJSON 流事件必须为 dict")
    is_done = event.get("type") == "done"
    return ndjson_line(event), is_done


def stream_ndjson(event_iter):
    """将事件迭代器包装为 Flask 流式 NDJSON Response。

    关键保证：
    1. 构造 Response 前先预拉取并编码首帧：若业务在首行前抛 ApiError/ValidationError，
       直接走 Flask 常规错误处理器返回 HTTP 4xx/5xx 标准 JSON，不会误回 HTTP 200。
    2. 一旦发出首帧进入流式阶段，后续异常捕获并输出单行 error 帧后立即结束，绝不补发 done。
    3. 发出 done 帧后自动停止，并在 finally 关闭底层迭代器释放上游资源。
    """
    iterator = iter(event_iter)
    first_encoded = None
    try:
        first_event = next(iterator)
        first_encoded = _encode_event(first_event)
    except StopIteration:
        first_encoded = None
    except Exception:
        if hasattr(iterator, "close"):
            iterator.close()
        raise

    def generate():
        try:
            done_sent = False
            if first_encoded is not None:
                line, is_done = first_encoded
                done_sent = is_done
                yield line
                if done_sent:
                    return

            try:
                for event in iterator:
                    if done_sent:
                        break
                    line, is_done = _encode_event(event)
                    done_sent = is_done
                    yield line
                    if done_sent:
                        break
            except ApiError as err:
                current_app.logger.warning("ndjson stream api error: code=%s", err.code)
                yield ndjson_line(ndjson_error(err.code, err.message))
            except Exception:
                current_app.logger.exception("ndjson stream interrupted")
                yield ndjson_line(ndjson_error(STREAM_INTERRUPTED_CODE, STREAM_INTERRUPTED_MESSAGE))
        finally:
            if hasattr(iterator, "close"):
                iterator.close()

    response = Response(stream_with_context(generate()), status=200, mimetype="application/x-ndjson")
    response.headers["Content-Type"] = NDJSON_MIMETYPE
    response.headers["Cache-Control"] = "no-cache"
    response.headers["X-Accel-Buffering"] = "no"
    return response
