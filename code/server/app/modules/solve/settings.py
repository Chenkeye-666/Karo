"""solve 模块内配置读取：优先 current_app.config，其次环境变量，最后内置默认值。

本期不改全局 app/config.py，故 SOLVE_* / OCR_* 收敛在模块内；SOLVE_* 未配置时会回退到全局 LLM_*，
且仍允许同名环境变量覆盖；后续若迁入 app/config.py，同名 key 会自动优先命中，本文件无需改动。
"""

import os

from flask import current_app

DEFAULT_SOLVE_LLM_MODEL = "deepseek-chat"
DEFAULT_SOLVE_LLM_TIMEOUT_SECONDS = 30.0
DEFAULT_SOLVE_LLM_MAX_TOKENS = 2048
DEFAULT_SOLVE_MAX_IMAGE_BYTES = 10 * 1024 * 1024
DEFAULT_OCR_PROVIDER = "mock"


def _config():
    try:
        return current_app.config
    except RuntimeError:
        return {}


def _read(config_key: str, env_key: str, default):
    cfg = _config()
    value = cfg.get(config_key) if cfg else None
    if value is None:
        raw = os.getenv(env_key)
        value = default if raw is None or not str(raw).strip() else str(raw).strip()
    return value


def _read_number(config_key: str, env_key: str, default, cast):
    raw = _read(config_key, env_key, default)
    try:
        return cast(raw)
    except (TypeError, ValueError):
        return default


def _read_chain(pairs, default):
    """按 (config_key, env_key) 顺序读取：每个键先 current_app.config 再同名环境变量。"""
    cfg = _config()
    for config_key, env_key in pairs:
        if cfg:
            value = cfg.get(config_key)
            if value is not None and str(value).strip():
                return str(value).strip()
        raw = os.getenv(env_key)
        if raw is not None and str(raw).strip():
            return str(raw).strip()
    return default


def _read_number_chain(pairs, default, cast):
    raw = _read_chain(pairs, default)
    try:
        return cast(raw)
    except (TypeError, ValueError):
        return default


def solve_llm_model() -> str:
    """求解模型 id（回退全局 LLM_MODEL；落库列宽 64，故截断）。"""
    return str(_read_chain(
        (("SOLVE_LLM_MODEL", "SOLVE_LLM_MODEL"), ("LLM_MODEL", "LLM_MODEL")),
        DEFAULT_SOLVE_LLM_MODEL,
    ))[:64]


def solve_llm_timeout_seconds() -> float:
    return _read_number_chain(
        (("SOLVE_LLM_TIMEOUT_SECONDS", "SOLVE_LLM_TIMEOUT_SECONDS"),
         ("LLM_TIMEOUT_SECONDS", "LLM_TIMEOUT_SECONDS")),
        DEFAULT_SOLVE_LLM_TIMEOUT_SECONDS,
        float,
    )


def solve_llm_max_tokens() -> int:
    return _read_number("SOLVE_LLM_MAX_TOKENS", "SOLVE_LLM_MAX_TOKENS", DEFAULT_SOLVE_LLM_MAX_TOKENS, int)


def solve_max_image_bytes() -> int:
    return _read_number("SOLVE_MAX_IMAGE_BYTES", "SOLVE_MAX_IMAGE_BYTES", DEFAULT_SOLVE_MAX_IMAGE_BYTES, int)


def ocr_provider() -> str:
    """OCR 供应商：显式 OCR_PROVIDER 优先；未配置时按 VISION_MODEL/VISION_API_KEY 自动探测 real/mock。"""
    explicit = str(_read("OCR_PROVIDER", "OCR_PROVIDER", "") or "").strip()
    if explicit:
        return explicit.lower()
    vision_model = str(_read("VISION_MODEL", "VISION_MODEL", "") or "").strip()
    vision_key = str(_read("VISION_API_KEY", "VISION_API_KEY", "") or "").strip()
    return "real" if (vision_model or vision_key) else "mock"


def ocr_api_key() -> str:
    return str(_read("OCR_API_KEY", "OCR_API_KEY", "") or "").strip()


def ocr_base_url() -> str:
    return str(_read("OCR_BASE_URL", "OCR_BASE_URL", "") or "").strip()
