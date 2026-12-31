import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DEV_ENVS = frozenset({"development", "dev", "local", "test", "testing"})
DEV_SECRET_KEY = "karo-dev-secret"


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off")


class Config:
    """框架配置：只保留鉴权与基础运行需要的最小项。"""

    ENV = os.getenv("APP_ENV", "development")
    SECRET_KEY = os.getenv("SECRET_KEY") or DEV_SECRET_KEY
    JWT_TTL_SECONDS = int(os.getenv("JWT_TTL_SECONDS", str(7 * 24 * 3600)))
    SQLALCHEMY_DATABASE_URI = os.getenv("DATABASE_URL", "sqlite:///" + os.path.join(BASE_DIR, "karo.db"))
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    CREATE_ALL = _env_bool("CREATE_ALL", ENV.strip().lower() in DEV_ENVS)
    ALLOW_DEV_OTP = ENV.strip().lower() in DEV_ENVS

    # 微信小程序登录配置（个人主体 wx.login + jscode2session 即可用；非开发环境禁止无密钥 mock）
    WX_APPID = os.getenv("WX_APPID", "").strip()
    WX_APPSECRET = os.getenv("WX_APPSECRET", "").strip()
    WX_API_BASE_URL = os.getenv("WX_API_BASE_URL", "https://api.weixin.qq.com").rstrip("/")
    WX_TIMEOUT_SECONDS = float(os.getenv("WX_TIMEOUT_SECONDS", "8"))
    ALLOW_MOCK_WECHAT_LOGIN = ENV.strip().lower() in DEV_ENVS

    # LLM / AI 公共层配置（OpenAI 兼容；LLM_API_KEY 为空时自动降级本地可控 mock 流式）
    LLM_API_KEY = os.getenv("LLM_API_KEY", "").strip()
    LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1").rstrip("/")
    LLM_MODEL = os.getenv("LLM_MODEL", "deepseek-chat")
    LLM_TIMEOUT_SECONDS = float(os.getenv("LLM_TIMEOUT_SECONDS", "30"))
    LLM_STREAM_MAX_SECONDS = float(os.getenv("LLM_STREAM_MAX_SECONDS", "120"))
    AI_DAILY_QUOTA_PER_USER = int(os.getenv("AI_DAILY_QUOTA_PER_USER", "100"))

    # 视觉大模型 OCR 公共层配置（缺省自动回退复用 LLM_*；走独立 scope='ocr' 日额度桶不挤占对话/解题）
    VISION_API_KEY = os.getenv("VISION_API_KEY", "").strip()
    VISION_BASE_URL = os.getenv("VISION_BASE_URL", "").strip().rstrip("/")
    VISION_MODEL = os.getenv("VISION_MODEL", "").strip()
    VISION_TIMEOUT_SECONDS = float(os.getenv("VISION_TIMEOUT_SECONDS", "45"))
    VISION_MAX_IMAGE_BYTES = int(os.getenv("VISION_MAX_IMAGE_BYTES", str(10 * 1024 * 1024)))
    OCR_DAILY_QUOTA_PER_USER = int(os.getenv("OCR_DAILY_QUOTA_PER_USER", "30"))

    # 存储与智脑解析配置（本地 uploads/ 与后续 OSS/COS 一键切换）
    STORAGE_BACKEND = os.getenv("STORAGE_BACKEND", "local").strip().lower()
    UPLOAD_DIR = os.getenv("UPLOAD_DIR", os.path.join(BASE_DIR, "uploads"))
    BRAIN_MAX_FILE_BYTES = int(os.getenv("BRAIN_MAX_FILE_BYTES", str(20 * 1024 * 1024)))
    BRAIN_MAX_DOCX_XML_BYTES = int(os.getenv("BRAIN_MAX_DOCX_XML_BYTES", str(10 * 1024 * 1024)))
    BRAIN_MAX_CHUNKS = int(os.getenv("BRAIN_MAX_CHUNKS", "500"))
    BRAIN_STALE_PARSING_SECONDS = int(os.getenv("BRAIN_STALE_PARSING_SECONDS", "300"))
    BRAIN_ASYNC_PARSE = _env_bool("BRAIN_ASYNC_PARSE", True)

    # 全局请求体上限（略高于单文件上传上限以容纳 multipart 边界与表单字段）
    MAX_CONTENT_LENGTH = int(os.getenv("MAX_CONTENT_LENGTH", str(BRAIN_MAX_FILE_BYTES + 1024 * 1024)))

    # 微信内容安全审核配置（V1.0 生产上架加固；默认关闭，开启后自动对接 wxa/msg_sec_check）
    CONTENT_SAFETY_ENABLED = _env_bool("CONTENT_SAFETY_ENABLED", False)
    CONTENT_SAFETY_FAIL_OPEN = _env_bool("CONTENT_SAFETY_FAIL_OPEN", True)
    CONTENT_SAFETY_TIMEOUT_SECONDS = float(os.getenv("CONTENT_SAFETY_TIMEOUT_SECONDS", "5"))


class TestingConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = os.getenv("TEST_DATABASE_URL", "sqlite:///:memory:")
    CREATE_ALL = _env_bool("CREATE_ALL", os.getenv("APP_ENV", "development").strip().lower() in DEV_ENVS)
    ALLOW_DEV_OTP = True
    WX_APPID = ""
    WX_APPSECRET = ""
    ALLOW_MOCK_WECHAT_LOGIN = True
    LLM_API_KEY = ""
    VISION_API_KEY = ""
    VISION_MODEL = ""
    AI_DAILY_QUOTA_PER_USER = 100
    OCR_DAILY_QUOTA_PER_USER = 30
    BRAIN_ASYNC_PARSE = False
    CONTENT_SAFETY_ENABLED = False
