"""account 路由：ACC-01 / ACC-03 / ACC-06 / ACC-07 已实现，ACC-04 待实现。"""

from flask import Blueprint, g, request

from app.common.auth import auth_required
from app.common.response import failure, success
from app.modules.account import service
from app.modules.account.schemas import LoginSchema, MeUpdateSchema, OtpSendSchema, PrivacySchema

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
    return success(service.get_profile(g.user_id))


@bp.put("/privacy")
@auth_required
def update_privacy():
    payload = PrivacySchema().load(request.get_json(silent=True) or {})
    return success(service.update_privacy(g.user_id, payload))


@bp.post("/questionnaire")
@auth_required
def submit_questionnaire():
    return _todo("POST /questionnaire", "ACC-04", "B", "W2", "§1 ACC-04")


@bp.get("/devices")
@auth_required
def list_devices():
    return success(service.list_devices(g.user_id))
