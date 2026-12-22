"""twin 路由层：全部 8 个端点已落地（config / profile / messages / memory / proactive / intimacy / mood）。"""

from flask import Blueprint, g, request

from app.common.auth import auth_required
from app.common.errors import get_json_object
from app.common.response import success
from app.common.streaming import stream_ndjson
from app.modules.twin import service
from app.modules.twin.schemas import (
    IntimacySchema,
    MemorySearchSchema,
    MessageListQuerySchema,
    TwinConfigSchema,
    TwinMessageSchema,
)

bp = Blueprint("twin", __name__, url_prefix="/api/v1/twin")


@bp.post("/config")
@auth_required
def select_avatar():
    payload = TwinConfigSchema().load(get_json_object())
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
    payload = TwinMessageSchema().load(get_json_object())
    events = service.stream_message_events(g.user_id, payload, g.client_tz)
    return stream_ndjson(events)


@bp.post("/memory/search")
@auth_required
def search_memory():
    payload = MemorySearchSchema().load(get_json_object())
    return success(service.search_memory(g.user_id, payload))


@bp.get("/proactive")
@auth_required
def list_proactive():
    return success(service.list_proactive(g.user_id, client_tz=g.client_tz))


@bp.post("/intimacy")
@auth_required
def add_intimacy():
    payload = IntimacySchema().load(get_json_object())
    return success(service.add_intimacy(g.user_id, payload, client_tz=g.client_tz))


@bp.get("/mood")
@auth_required
def get_mood():
    return success(service.get_mood(g.user_id, client_tz=g.client_tz))
