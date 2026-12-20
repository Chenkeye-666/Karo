"""twin 路由层：已实现 6 个端点（config/profile/messages GET+POST/intimacy/mood），其余 2 个 V0.3 端点保持 501。"""

from flask import Blueprint, g, request

from app.common.auth import auth_required
from app.common.errors import get_json_object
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
    return _todo("POST /memory/search", "TWN-04", "B", "后续", "后续版本")


@bp.get("/proactive")
@auth_required
def list_proactive():
    return _todo("GET /proactive", "TWN-06", "B", "后续", "后续版本")


@bp.post("/intimacy")
@auth_required
def add_intimacy():
    payload = IntimacySchema().load(get_json_object())
    return success(service.add_intimacy(g.user_id, payload, client_tz=g.client_tz))


@bp.get("/mood")
@auth_required
def get_mood():
    return success(service.get_mood(g.user_id, client_tz=g.client_tz))
