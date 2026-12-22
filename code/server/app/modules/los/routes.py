"""los 路由层（V0.3 骨架）：LOS-01/02 共 3 个端点 501 占位，严格遵循鉴权与契约规范。"""

from flask import Blueprint

from app.common.auth import auth_required
from app.common.response import failure
from app.modules.los import models as _los_models  # noqa: F401

bp = Blueprint("los", __name__, url_prefix="/api/v1/los")


def _todo(path, func, owner, sprint, spec):
    message = f"los {path}：负责人 {owner} / Sprint {sprint} / 功能 {func} / 规格书 {spec}"
    return failure("NOT_IMPLEMENTED", message, 501)


@bp.post("/events")
@auth_required
def ingest_event():
    return _todo("POST /events", "LOS-01", "B", "后续", "§7 LOS-01")


@bp.get("/profile")
@auth_required
def get_profile():
    return _todo("GET /profile", "LOS-02", "B", "后续", "§7 LOS-02")


@bp.post("/profile/rebuild")
@auth_required
def rebuild_profile():
    return _todo("POST /profile/rebuild", "LOS-02", "B", "后续", "§7 LOS-02")
