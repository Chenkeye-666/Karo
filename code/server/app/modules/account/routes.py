"""account 路由：ACC-01 / ACC-03 已实现，其余接口待后续 PR 实现。"""

from flask import Blueprint, g, request

from app.common.auth import auth_required
from app.common.response import failure, success
from app.modules.account import service
from app.modules.account.schemas import LoginSchema, MeUpdateSchema, OtpSendSchema

bp = Blueprint("account", __name__, url_prefix="/api/v1/account")


def _todo(path, func, owner, sprint, spec):
    message = f"account {path}：负责人 {owner} / Sprint {sprint} / 功能 {func} / 规格书 {spec}"
    return failure("NOT_IMPLEMENTED", message, 501)


@bp.post("/otp/send")
def send_otp():
    payload = OtpSendSchema().load(request.get_json(silent=True) or {})
    return success(service.send_otp(payload))


@bp.post("/login")
def login():
    payload = LoginSchema().load(request.get_json(silent=True) or {})
    return success(service.login(payload))

@bp.get("/me")
@auth_required
def get_me():
    return success(service.get_me(g.user_id))


@bp.patch("/me")
@auth_required
def update_me():
    payload = MeUpdateSchema().load(request.get_json(silent=True) or {})
    return success(service.update_me(g.user_id, payload))

@bp.get("/profile")
@auth_required
def get_profile():
    return _todo("GET /profile", "ACC-06", "B", "W2", "§1 ACC-06")

@bp.put("/privacy")
@auth_required
def update_privacy():
    return _todo("PUT /privacy", "ACC-06", "B", "W2", "§1 ACC-06")

@bp.post("/questionnaire")
@auth_required
def submit_questionnaire():
    return _todo("POST /questionnaire", "ACC-04", "B", "W2", "§1 ACC-04")

@bp.get("/devices")
@auth_required
def list_devices():
    return _todo("GET /devices", "ACC-07", "B", "W2", "§1 ACC-07")
