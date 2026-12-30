"""solve 路由：OCR、提交求解、详情读、错题本、hints、variants 全部端点已接线。"""

from flask import Blueprint, g, request

from app.common.auth import auth_required
from app.common.errors import get_json_object
from app.common.response import success
from app.common.streaming import stream_ndjson
from app.modules.solve import service as solve_service
from app.modules.solve.schemas import HintSchema, OcrSchema, SessionListSchema, SolveCreateSchema, VariantSchema, WrongCreateSchema, WrongListSchema, WrongUpdateSchema

bp = Blueprint("solve", __name__, url_prefix="/api/v1/solve")


@bp.post("/ocr")
@auth_required
def ocr():
    payload = OcrSchema().load(request.form.to_dict())
    file_storage = request.files.get("file")
    return success(solve_service.ocr(g.user_id, file_storage, payload))


@bp.post("/sessions")
@auth_required
def create_session():
    payload = SolveCreateSchema().load(get_json_object())
    events = solve_service.create_session(g.user_id, payload, g.client_tz)
    return stream_ndjson(events)


@bp.get("/sessions/<int:session_id>")
@auth_required
def get_session(session_id):
    return success(solve_service.get_session(g.user_id, session_id))


@bp.get("/sessions")
@auth_required
def list_sessions():
    params = SessionListSchema().load(request.args)
    return success(solve_service.list_sessions(g.user_id, params))


@bp.post("/wrongs")
@auth_required
def create_wrong():
    payload = WrongCreateSchema().load(get_json_object())
    return success(solve_service.create_wrong(g.user_id, payload), status=201)


@bp.get("/wrongs")
@auth_required
def list_wrongs():
    params = WrongListSchema().load(request.args)
    return success(solve_service.list_wrongs(g.user_id, params))


@bp.patch("/wrongs/<int:wrong_id>")
@auth_required
def update_wrong(wrong_id):
    payload = WrongUpdateSchema().load(get_json_object())
    return success(solve_service.update_wrong(g.user_id, wrong_id, payload))


@bp.delete("/wrongs/<int:wrong_id>")
@auth_required
def delete_wrong(wrong_id):
    return success(solve_service.delete_wrong(g.user_id, wrong_id))


@bp.post("/hints")
@auth_required
def hints():
    payload = HintSchema().load(get_json_object())
    return success(solve_service.hints(g.user_id, payload, g.client_tz))


@bp.post("/variants")
@auth_required
def variants():
    payload = VariantSchema().load(get_json_object())
    return success(solve_service.variants(g.user_id, payload, g.client_tz))
