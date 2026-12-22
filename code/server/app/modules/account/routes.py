"""account 路由：ACC-01~07 共 10 端点已实现，ACC-08 数据导出/注销 4 端点为 V0.3 骨架 501 占位。"""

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
    return success(service.revoke_device(g.user_id, device_id))


@bp.post("/data-export")
@auth_required
def create_data_export():
    return _todo("POST /data-export", "ACC-08", "B", "后续", "§1 ACC-08")


@bp.get("/data-requests")
@auth_required
def list_data_requests():
    return _todo("GET /data-requests", "ACC-08", "B", "后续", "§1 ACC-08")


@bp.post("/delete-request")
@auth_required
def create_delete_request():
    return _todo("POST /delete-request", "ACC-08", "B", "后续", "§1 ACC-08")


@bp.post("/delete-request/cancel")
@auth_required
def cancel_delete_request():
    return _todo("POST /delete-request/cancel", "ACC-08", "B", "后续", "§1 ACC-08")
