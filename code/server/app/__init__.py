import os
import re
import uuid
from zoneinfo import ZoneInfo

from flask import Flask, g, request
from sqlalchemy import event, text

from app.common.errors import ApiError, register_error_handlers
from app.common.response import failure, success
from app.config import Config, DEV_ENVS, DEV_SECRET_KEY
from app.extensions import db

# 微信小程序真机/旧基础库不支持 PATCH：白名单内允许 POST + X-HTTP-Method-Override: PATCH 转发
_WECHAT_PATCH_PATHS = re.compile(
    r"^/api/v1/(?:"
    r"account/me"
    r"|timer/sessions/[1-9][0-9]*"
    r"|solve/wrongs/[1-9][0-9]*"
    r"|palace/items/[1-9][0-9]*"
    r"|palace/room"
    r"|brain/notes/[1-9][0-9]*"
    r")$"
)


def _with_wechat_patch_override(wsgi_app):
    """WSGI 中间件：将白名单路径的 POST + X-HTTP-Method-Override: PATCH 改写为 PATCH。"""

    def dispatch(environ, start_response):
        override = (environ.get("HTTP_X_HTTP_METHOD_OVERRIDE") or "").strip().upper()
        if (
            environ.get("REQUEST_METHOD") == "POST"
            and override == "PATCH"
            and _WECHAT_PATCH_PATHS.fullmatch(environ.get("PATH_INFO", ""))
        ):
            environ = dict(environ, REQUEST_METHOD="PATCH")
        return wsgi_app(environ, start_response)

    return dispatch


def _sync_runtime_env(app, config_object):
    """兼容运行期环境变量变化（如测试 monkeypatch 或容器注入），同时尊重显式 Config 子类覆盖。"""
    cls_dict = getattr(config_object, "__dict__", {})

    if config_object is Config or "SECRET_KEY" not in cls_dict:
        app.config["SECRET_KEY"] = (os.getenv("SECRET_KEY") or "").strip() or DEV_SECRET_KEY

    if config_object is Config or "CREATE_ALL" not in cls_dict:
        raw_create_all = os.getenv("CREATE_ALL")
        if raw_create_all is not None and raw_create_all.strip():
            app.config["CREATE_ALL"] = raw_create_all.strip().lower() not in ("0", "false", "no", "off")
        else:
            app.config["CREATE_ALL"] = str(app.config.get("ENV", "")).strip().lower() in DEV_ENVS

    if config_object is Config or "WX_APPID" not in cls_dict:
        app.config["WX_APPID"] = (os.getenv("WX_APPID") or "").strip()
    if config_object is Config or "WX_APPSECRET" not in cls_dict:
        app.config["WX_APPSECRET"] = (os.getenv("WX_APPSECRET") or "").strip()

    env_name = str(app.config.get("ENV", "")).strip().lower()
    if not app.config.get("TESTING", False) and env_name not in DEV_ENVS:
        app.config["ALLOW_DEV_OTP"] = False
        app.config["ALLOW_MOCK_WECHAT_LOGIN"] = False
        secret = str(app.config.get("SECRET_KEY") or "").strip()
        if not secret or secret == DEV_SECRET_KEY:
            raise RuntimeError("非开发环境必须通过环境变量提供非默认 SECRET_KEY，禁止使用开发默认值")
        if len(secret) < 32:
            app.logger.warning("SECRET_KEY 长度不足 32 字节，生产环境建议使用至少 32 字节随机密钥")


def _configure_database(app):
    """按方言配置连接池保活（MySQL）或并发 WAL/外键（本地文件 SQLite）。"""
    uri = str(app.config.get("SQLALCHEMY_DATABASE_URI") or "")
    if not uri.startswith("sqlite"):
        engine_opts = dict(app.config.get("SQLALCHEMY_ENGINE_OPTIONS") or {})
        engine_opts.setdefault("pool_pre_ping", True)
        engine_opts.setdefault("pool_recycle", 1800)
        app.config["SQLALCHEMY_ENGINE_OPTIONS"] = engine_opts

    db.init_app(app)

    if uri.startswith("sqlite:///") and ":memory:" not in uri:
        with app.app_context():
            @event.listens_for(db.engine, "connect")
            def _set_sqlite_pragmas(dbapi_conn, _conn_record):
                cursor = dbapi_conn.cursor()
                try:
                    cursor.execute("PRAGMA journal_mode=WAL")
                    cursor.execute("PRAGMA busy_timeout=5000")
                    cursor.execute("PRAGMA foreign_keys=ON")
                finally:
                    cursor.close()


def create_app(config_object=Config):
    app = Flask(__name__)
    app.config.from_object(config_object)
    _sync_runtime_env(app, config_object)
    _configure_database(app)

    # 公共基础设施模型显式导入（确保本地 SQLite / TestingConfig 下 db.create_all() 建齐全部表）
    from app.common import models as _common_models  # noqa: F401

    # 7 个业务模块显式注册（无自动发现）：6 个 V0.1/V0.2 模块 + V0.3 LOS 轻量骨架模块
    from app.modules.account.routes import bp as account_bp
    from app.modules.brain.routes import bp as brain_bp
    from app.modules.los.routes import bp as los_bp
    from app.modules.palace.routes import bp as palace_bp
    from app.modules.solve.routes import bp as solve_bp
    from app.modules.timer.routes import bp as timer_bp
    from app.modules.twin.routes import bp as twin_bp

    for module_bp in (account_bp, timer_bp, twin_bp, brain_bp, solve_bp, palace_bp, los_bp):
        app.register_blueprint(module_bp)
    register_error_handlers(app)

    @app.get("/healthz")
    def healthz():
        """轻量运维探针（不计入 58 业务契约端点，不校验时区与登录态）。"""
        try:
            db.session.execute(text("SELECT 1"))
        except Exception:
            app.logger.exception("healthz db check failed")
            return failure("INTERNAL_ERROR", "数据库探活失败", 503)
        return success({"status": "ok"})

    @app.before_request
    def prepare_request_context():
        req_id = (request.headers.get("X-Request-Id") or "").strip()[:64]
        g.request_id = req_id or uuid.uuid4().hex

        # 业务 API 强依赖客户端时区（自然日/统计口径）：仅对 /api/v1/ 生效，不拦截 /healthz
        if not request.path.startswith("/api/v1/"):
            return
        tz_name = request.headers.get("X-Client-Timezone", "").strip()
        if not tz_name:
            raise ApiError("TIMEZONE_REQUIRED", "缺少 X-Client-Timezone 请求头", 400)
        try:
            g.client_tz = ZoneInfo(tz_name)
        except Exception:
            raise ApiError("TIMEZONE_INVALID", "X-Client-Timezone 不是合法 IANA 时区", 400) from None
        g.client_tz_name = tz_name

    @app.after_request
    def attach_request_id_header(response):
        req_id = getattr(g, "request_id", None)
        if req_id:
            response.headers["X-Request-Id"] = req_id
        return response

    # 建表：本地开发用 create_all；生产以 schema.sql / 迁移为准，可用 CREATE_ALL=1 显式覆盖
    if app.config.get("CREATE_ALL", True):
        with app.app_context():
            db.create_all()

    app.wsgi_app = _with_wechat_patch_override(app.wsgi_app)
    return app
