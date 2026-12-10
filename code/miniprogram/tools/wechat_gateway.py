"""Run the existing Flask app with WeChat request-method compatibility."""
import re
import sys
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
PATCH_PATH = re.compile(
    r"/api/v1/(?:account/me|timer/sessions/[1-9][0-9]*|"
    r"solve/wrongs/[1-9][0-9]*|palace/items/[1-9][0-9]*)"
)


def with_wechat_methods(wsgi_app):
    def dispatch(environ, start_response):
        if (environ.get("REQUEST_METHOD") == "POST"
                and environ.get("HTTP_X_HTTP_METHOD_OVERRIDE") == "PATCH"
                and PATCH_PATH.fullmatch(environ.get("PATH_INFO", ""))):
            environ = dict(environ, REQUEST_METHOD="PATCH")
        return wsgi_app(environ, start_response)
    return dispatch


def create_app():
    sys.path.insert(0, str(SERVER_DIR))
    from app import create_app as create_server_app

    app = create_server_app()
    app.wsgi_app = with_wechat_methods(app.wsgi_app)
    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=5000)
