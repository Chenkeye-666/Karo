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


class TestingConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = os.getenv("TEST_DATABASE_URL", "sqlite:///:memory:")
    ALLOW_DEV_OTP = True
