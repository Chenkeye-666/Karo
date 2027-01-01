"""los 路由层：LOS-01~07 共 8 个端点全部已实现。"""

from flask import Blueprint, g, request

from app.common.auth import auth_required
from app.common.errors import get_json_object
from app.common.response import success
from app.modules.los import service
from app.modules.los.schemas import (
    LosEvaluateSchema,
    LosEventCreateSchema,
    LosSignalFeedbackSchema,
    LosSignalListSchema,
    LosStatsQuerySchema,
)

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


@bp.get("/rules")
@auth_required
def list_rules():
    return success(service.list_rules(g.user_id))


@bp.post("/decisions/evaluate")
@auth_required
def evaluate_decisions():
    payload = LosEvaluateSchema().load(get_json_object())
    return success(service.evaluate_decisions(g.user_id, payload, client_tz=g.client_tz))


@bp.get("/signals")
@auth_required
def list_signals():
    params = LosSignalListSchema().load(request.args)
    return success(service.list_signals(g.user_id, params))


@bp.post("/signals/<int:signal_id>/feedback")
@auth_required
def submit_signal_feedback(signal_id):
    payload = LosSignalFeedbackSchema().load(get_json_object())
    return success(service.submit_signal_feedback(g.user_id, signal_id, payload))


@bp.get("/stats")
@auth_required
def get_signal_stats():
    params = LosStatsQuerySchema().load(request.args)
    return success(service.get_signal_stats(g.user_id, params))
