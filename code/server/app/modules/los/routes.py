"""los 路由层：LOS-01/02（3 端点 V0.3 已落地）+ LOS-03~07（5 端点 V1.0 骨架 501 占位）。"""

from flask import Blueprint, g

from app.common.auth import auth_required
from app.common.errors import get_json_object
from app.common.response import failure, success
from app.modules.los import service
from app.modules.los.schemas import LosEventCreateSchema

bp = Blueprint("los", __name__, url_prefix="/api/v1/los")


def _todo(path, func, owner, sprint, spec):
    message = f"los {path}：负责人 {owner} / Sprint {sprint} / 功能 {func} / 规格书 {spec}"
    return failure("NOT_IMPLEMENTED", message, 501)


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


@bp.get("/rules")
@auth_required
def list_rules():
    return _todo("GET /rules", "LOS-03", "B", "后续", "§7 LOS-03")


@bp.post("/decisions/evaluate")
@auth_required
def evaluate_decisions():
    return _todo("POST /decisions/evaluate", "LOS-04", "B", "后续", "§7 LOS-04")


@bp.get("/signals")
@auth_required
def list_signals():
    return _todo("GET /signals", "LOS-05", "B", "后续", "§7 LOS-05")


@bp.post("/signals/<int:signal_id>/feedback")
@auth_required
def submit_signal_feedback(signal_id):
    return _todo("POST /signals/{id}/feedback", "LOS-06", "B", "后续", "§7 LOS-06")


@bp.get("/stats")
@auth_required
def get_signal_stats():
    return _todo("GET /stats", "LOS-06", "B", "后续", "§7 LOS-06")
