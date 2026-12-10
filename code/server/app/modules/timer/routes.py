"""timer 路由：9 个端点全部已实现，无 501 占位。"""

from flask import Blueprint, g, request

from app.common.auth import auth_required
from app.common.response import success
from app.modules.timer.schemas import (
    CheckinOutSchema,
    InterruptSchema,
    MonthStatsQuerySchema,
    SessionCreateSchema,
    SessionListQuerySchema,
    SessionOutSchema,
    SessionUpdateSchema,
    StatsQuerySchema,
)
from app.modules.timer import service as timer_service

bp = Blueprint("timer", __name__, url_prefix="/api/v1/timer")


def _dump(session):
    data = SessionOutSchema().dump(session)
    data["elapsed_sec"] = timer_service.elapsed_sec(session)
    return data


@bp.post("/sessions")
@auth_required
def create_session():
    # countdown 到点懒结算，保证任何入口看到的状态都已收敛
    timer_service.settle_expired(g.user_id, g.client_tz)
    payload = SessionCreateSchema().load(request.get_json(silent=True) or {})
    session = timer_service.create_session(g.user_id, payload)
    return success({"session": _dump(session)}, status=201)

@bp.patch("/sessions/<int:session_id>")
@auth_required
def update_session(session_id):
    timer_service.settle_expired(g.user_id, g.client_tz)
    payload = SessionUpdateSchema().load(request.get_json(silent=True) or {})
    session, _ = timer_service.update_session(g.user_id, session_id, payload, g.client_tz)
    return success({"session": _dump(session)}, status=200)

@bp.post("/sessions/<int:session_id>/complete")
@auth_required
def complete_session(session_id):
    timer_service.settle_expired(g.user_id, g.client_tz)
    session, _, checkin_info = timer_service.complete_session(g.user_id, session_id, {}, g.client_tz)
    checkin_dict = CheckinOutSchema().dump(checkin_info) if checkin_info else None
    return success({"session": _dump(session), "checkin": checkin_dict}, status=200)

@bp.post("/sessions/<int:session_id>/abort")
@auth_required
def abort_session(session_id):
    timer_service.settle_expired(g.user_id, g.client_tz)
    session, _ = timer_service.abort_session(g.user_id, session_id, {})
    return success({"session": _dump(session)}, status=200)

@bp.get("/sessions/active")
@auth_required
def active_session():
    timer_service.settle_expired(g.user_id, g.client_tz)
    session = timer_service.active_session(g.user_id)
    return success({"session": _dump(session) if session else None})

@bp.get("/sessions")
@auth_required
def list_sessions():
    timer_service.settle_expired(g.user_id, g.client_tz)
    params = SessionListQuerySchema().load(request.args)
    items, total = timer_service.list_sessions(g.user_id, params["limit"], params.get("subject_tag"))
    return success({"items": [_dump(item) for item in items], "total": total})

@bp.get("/stats")
@auth_required
def get_stats():
    timer_service.settle_expired(g.user_id, g.client_tz)
    params = StatsQuerySchema().load(request.args)
    data = timer_service.get_stats(g.user_id, params, g.client_tz)
    return success(data)

@bp.post("/sessions/<int:session_id>/interrupt")
@auth_required
def report_interrupt(session_id):
    timer_service.settle_expired(g.user_id, g.client_tz)
    payload = InterruptSchema().load(request.get_json(silent=True) or {})
    session = timer_service.report_interrupt(g.user_id, session_id, payload)
    return success({"session": _dump(session)}, status=200)

@bp.get("/stats/month")
@auth_required
def get_month_stats():
    timer_service.settle_expired(g.user_id, g.client_tz)
    args = request.args.to_dict()
    if not args.get("month"):
        args.pop("month", None)
    params = MonthStatsQuerySchema().load(args)
    data = timer_service.get_month_stats(g.user_id, params, g.client_tz)
    return success(data)
