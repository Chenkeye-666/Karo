"""twin 路由层：已实现 W3 5 个端点（config/profile/messages GET+POST/intimacy），其余 3 个后续端点保持 501。"""

from flask import Blueprint, g, request

from app.common.auth import auth_required
from app.common.response import failure, success
from app.common.streaming import stream_ndjson
from app.modules.twin import service
from app.modules.twin.schemas import (
    IntimacySchema,
    MessageListQuerySchema,
    TwinConfigSchema,
    TwinMessageSchema,
)

bp = Blueprint("twin", __name__, url_prefix="/api/v1/twin")


def _todo(path, func, owner, sprint, spec):
    message = f"twin {path}：负责人 {owner} / Sprint {sprint} / 功能 {func} / 规格书 {spec}"
    return failure("NOT_IMPLEMENTED", message, 501)


@bp.post("/config")
@auth_required
def select_avatar():
    payload = TwinConfigSchema().load(request.get_json(silent=True) or {})
    return success(service.select_avatar(g.user_id, payload))


@bp.get("/profile")
@auth_required
def get_profile():
    return success(service.get_profile(g.user_id))


@bp.get("/messages")
@auth_required
def list_messages():
    params = MessageListQuerySchema().load(request.args)
    return success(service.list_messages(g.user_id, params))


@bp.post("/messages")
@auth_required
def send_message():
    payload = TwinMessageSchema().load(request.get_json(silent=True) or {})
    events = service.stream_message_events(g.user_id, payload, g.client_tz)
    return stream_ndjson(events)


@bp.post("/memory/search")
@auth_required
def search_memory():
    return _todo("POST /memory/search", "TWN-04", "B", "后续", "后续版本")


@bp.get("/proactive")
@auth_required
def list_proactive():
    return _todo("GET /proactive", "TWN-06", "B", "后续", "后续版本")


@bp.post("/intimacy")
@auth_required
def add_intimacy():
    payload = IntimacySchema().load(request.get_json(silent=True) or {})
    return success(service.add_intimacy(g.user_id, payload))


@bp.get("/mood")
@auth_required
def get_mood():
    return _todo("GET /mood", "TWN-05", "B", "后续", "§3 TWN-05")
