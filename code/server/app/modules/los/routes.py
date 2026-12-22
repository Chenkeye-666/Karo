"""los 路由层（V0.3）：LOS-01 幂等事件汇聚与 LOS-02 统一学情画像读取/重放重建（3 端点已落地）。"""

from flask import Blueprint, g

from app.common.auth import auth_required
from app.common.errors import get_json_object
from app.common.response import success
from app.modules.los import service
from app.modules.los.schemas import LosEventCreateSchema

bp = Blueprint("los", __name__, url_prefix="/api/v1/los")


@bp.post("/events")
@auth_required
def ingest_event():
    payload = LosEventCreateSchema().load(get_json_object())
    data, status = service.ingest_event(g.user_id, payload)
    return success(data, status=status)


@bp.get("/profile")
@auth_required
def get_profile():
    return success(service.get_profile(g.user_id))


@bp.post("/profile/rebuild")
@auth_required
def rebuild_profile():
    return success(service.rebuild_profile(g.user_id))
