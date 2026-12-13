from flask import current_app, request
from marshmallow import ValidationError
from werkzeug.exceptions import HTTPException, RequestEntityTooLarge

from app.common.response import failure


class ApiError(Exception):
    """业务错误：service 层抛出，统一转成 {error, meta} 信封。"""

    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def get_json_object(*, allow_empty: bool = False) -> dict:
    """安全解析 JSON 对象请求体：拒绝非法 JSON 与非对象类型（如数组/数字），空正文按需返回 {}。"""
    raw = request.get_data(cache=True, as_text=True)
    if not raw or not raw.strip():
        if allow_empty:
            return {}
        return {}
    parsed = request.get_json(silent=True)
    if parsed is None:
        raise ApiError("VALIDATION_ERROR", "请求体必须为合法 JSON 对象", 422)
    if not isinstance(parsed, dict):
        raise ApiError("VALIDATION_ERROR", "请求体必须为 JSON 对象", 422)
    return parsed


def _flatten_validation_messages(messages, prefix=""):
    """递归展平 Marshmallow 嵌套字典/列表错误，避免对非字符串列表 join 触发 500 TypeError。"""
    parts = []
    if isinstance(messages, dict):
        for key, value in messages.items():
            key_str = str(key)
            next_prefix = f"{prefix}.{key_str}" if prefix else key_str
            parts.extend(_flatten_validation_messages(value, next_prefix))
    elif isinstance(messages, (list, tuple)):
        if all(not isinstance(item, (dict, list, tuple)) for item in messages):
            joined = "/".join(str(item) for item in messages)
            parts.append(f"{prefix}: {joined}" if prefix else joined)
        else:
            for idx, item in enumerate(messages):
                next_prefix = f"{prefix}[{idx}]" if prefix else f"[{idx}]"
                parts.extend(_flatten_validation_messages(item, next_prefix))
    else:
        text = str(messages)
        parts.append(f"{prefix}: {text}" if prefix else text)
    return parts


def register_error_handlers(app):
    @app.errorhandler(ApiError)
    def handle_api_error(err):
        return failure(err.code, err.message, err.status)

    @app.errorhandler(NotImplementedError)
    def handle_not_implemented(err):
        # service/repository 函数体默认 raise NotImplementedError，框架统一兜底为 501 占位
        return failure("NOT_IMPLEMENTED", str(err) or "接口待实现", 501)

    @app.errorhandler(ValidationError)
    def handle_validation_error(err):
        parts = _flatten_validation_messages(err.messages)
        message = "; ".join(part for part in parts if part)
        return failure("VALIDATION_ERROR", message or "参数不合法", 422)

    @app.errorhandler(RequestEntityTooLarge)
    def handle_request_too_large(_err):
        return failure("FILE_TOO_LARGE", "上传内容超过大小上限", 413)

    @app.errorhandler(HTTPException)
    def handle_http_error(err):
        return failure(err.name.upper().replace(" ", "_"), err.description, err.code)

    @app.errorhandler(Exception)
    def handle_unexpected_error(err):
        current_app.logger.exception("unhandled error")
        return failure("INTERNAL_ERROR", "服务异常", 500)
