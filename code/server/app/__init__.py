import os
import re
from zoneinfo import ZoneInfo

from flask import Flask, g, request

from app.common.errors import ApiError, register_error_handlers
from app.config import Config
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


def create_app(config_object=Config):
    app = Flask(__name__)
    app.config.from_object(config_object)
    db.init_app(app)

    if app.config.get("ENV") == "production" and not os.getenv("SECRET_KEY"):
        raise RuntimeError("生产环境必须通过环境变量提供 SECRET_KEY，禁止使用开发默认值")

    # 6 个业务模块显式注册（无自动发现）：routes 只声明接口，业务由团队按规格书实现
    from app.modules.account.routes import bp as account_bp
    from app.modules.brain.routes import bp as brain_bp
    from app.modules.palace.routes import bp as palace_bp
    from app.modules.solve.routes import bp as solve_bp
    from app.modules.timer.routes import bp as timer_bp
    from app.modules.twin.routes import bp as twin_bp

    for module_bp in (account_bp, timer_bp, twin_bp, brain_bp, solve_bp, palace_bp):
        app.register_blueprint(module_bp)
    register_error_handlers(app)

    @app.before_request
    def require_client_timezone():
        # 自然日/统计口径都依赖客户端时区：每个请求必须带 IANA 时区，否则 400
        tz_name = request.headers.get("X-Client-Timezone", "").strip()
        if not tz_name:
            raise ApiError("TIMEZONE_REQUIRED", "缺少 X-Client-Timezone 请求头", 400)
        try:
            g.client_tz = ZoneInfo(tz_name)
        except Exception:
            raise ApiError("TIMEZONE_INVALID", "X-Client-Timezone 不是合法 IANA 时区", 400) from None
        g.client_tz_name = tz_name

    # 建表：本地开发用 create_all；生产以 schema.sql / 迁移为准，可用 CREATE_ALL=1 显式覆盖
    if app.config.get("CREATE_ALL", True):
        with app.app_context():
            db.create_all()

    app.wsgi_app = _with_wechat_patch_override(app.wsgi_app)
    return app
