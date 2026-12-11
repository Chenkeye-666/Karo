import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


DEV_ENVS = frozenset({"development", "dev", "local", "test", "testing"})


class Config:
    """框架配置：只保留鉴权与后续建表需要的最小项。"""

    ENV = os.getenv("APP_ENV", "development")
    SECRET_KEY = os.getenv("SECRET_KEY") or "karo-dev-secret"
    JWT_TTL_SECONDS = int(os.getenv("JWT_TTL_SECONDS", str(7 * 24 * 3600)))
    SQLALCHEMY_DATABASE_URI = os.getenv("DATABASE_URL", "sqlite:///" + os.path.join(BASE_DIR, "karo.db"))
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    CREATE_ALL = os.getenv("APP_ENV", "development") != "production"
    ALLOW_DEV_OTP = ENV.strip().lower() in DEV_ENVS

    # LLM / AI 公共层配置（OpenAI 兼容；LLM_API_KEY 为空时自动降级本地可控 mock 流式）
    LLM_API_KEY = os.getenv("LLM_API_KEY", "").strip()
    LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1").rstrip("/")
    LLM_MODEL = os.getenv("LLM_MODEL", "deepseek-chat")
    LLM_TIMEOUT_SECONDS = float(os.getenv("LLM_TIMEOUT_SECONDS", "30"))
    AI_DAILY_QUOTA_PER_USER = int(os.getenv("AI_DAILY_QUOTA_PER_USER", "100"))

    # 存储与智脑解析配置（本地 uploads/ 与后续 OSS/COS 一键切换）
    STORAGE_BACKEND = os.getenv("STORAGE_BACKEND", "local").strip().lower()
    UPLOAD_DIR = os.getenv("UPLOAD_DIR", os.path.join(BASE_DIR, "uploads"))
    BRAIN_MAX_FILE_BYTES = int(os.getenv("BRAIN_MAX_FILE_BYTES", str(20 * 1024 * 1024)))
    BRAIN_ASYNC_PARSE = os.getenv("BRAIN_ASYNC_PARSE", "1").strip().lower() not in ("0", "false", "no")


class TestingConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = os.getenv("TEST_DATABASE_URL", "sqlite:///:memory:")
    ALLOW_DEV_OTP = True
    LLM_API_KEY = ""
    AI_DAILY_QUOTA_PER_USER = 100
    BRAIN_ASYNC_PARSE = False
