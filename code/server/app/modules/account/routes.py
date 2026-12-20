"""account 路由：ACC-01/02/03/04/05/06/07 共 9 个接口已实现，ACC-07 设备下线为 V0.2 501 占位。"""

from flask import Blueprint, g

from app.common.auth import auth_required
from app.common.errors import get_json_object
from app.common.response import failure, success
from app.modules.account import service
from app.modules.account.schemas import (
    LoginSchema,
    MeUpdateSchema,
    OtpSendSchema,
    PrivacySchema,
    QuestionnaireSchema,
    WechatLoginSchema,
)

bp = Blueprint("account", __name__, url_prefix="/api/v1/account")


def _todo(path, func, owner, sprint, spec):
    message = f"account {path}：负责人 {owner} / Sprint {sprint} / 功能 {func} / 规格书 {spec}"
    return failure("NOT_IMPLEMENTED", message, 501)


@bp.post("/otp/send")
def send_otp():
    payload = OtpSendSchema().load(get_json_object())
    return success(service.send_otp(payload))


@bp.post("/login")
def login():
    payload = LoginSchema().load(get_json_object())
    return success(service.login(payload))


@bp.post("/wechat/login")
def wechat_login():
    payload = WechatLoginSchema().load(get_json_object())
    return success(service.wechat_login(payload))


@bp.get("/me")
@auth_required
def get_me():
    return success(service.get_me(g.user_id))


@bp.patch("/me")
@auth_required
def update_me():
    payload = MeUpdateSchema().load(get_json_object(allow_empty=True))
    return success(service.update_me(g.user_id, payload))


@bp.get("/profile")
@auth_required
def get_profile():
    return success(service.get_profile(g.user_id))


@bp.put("/privacy")
@auth_required
def update_privacy():
    payload = PrivacySchema().load(get_json_object())
    return success(service.update_privacy(g.user_id, payload))


@bp.post("/questionnaire")
@auth_required
def submit_questionnaire():
    payload = QuestionnaireSchema().load(get_json_object())
    return success(service.submit_questionnaire(g.user_id, payload))


@bp.get("/devices")
@auth_required
def list_devices():
    return success(service.list_devices(g.user_id))


@bp.delete("/devices/<int:device_id>")
@auth_required
def revoke_device(device_id):
    return _todo("DELETE /devices/{id}", "ACC-07", "B", "后续", "§1 ACC-07")
