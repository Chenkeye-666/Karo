"""account 路由：全量 8 个接口（ACC-01/03/04/05/06/07）已实现。"""

from flask import Blueprint, g, request

from app.common.auth import auth_required
from app.common.response import success
from app.modules.account import service
from app.modules.account.schemas import (
    LoginSchema,
    MeUpdateSchema,
    OtpSendSchema,
    PrivacySchema,
    QuestionnaireSchema,
)

bp = Blueprint("account", __name__, url_prefix="/api/v1/account")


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
    payload = QuestionnaireSchema().load(request.get_json(silent=True) or {})
    return success(service.submit_questionnaire(g.user_id, payload))


@bp.get("/devices")
@auth_required
def list_devices():
    return success(service.list_devices(g.user_id))
