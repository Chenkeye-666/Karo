"""account 请求 Schema 声明（团队实现端点时在 routes 中 Schema().load() 使用）。"""

import re

from marshmallow import EXCLUDE, Schema, ValidationError, fields, pre_load, validate, validates_schema

from app.modules.account.questionnaire import aggregate_answers


class BaseSchema(Schema):
    class Meta:
        unknown = EXCLUDE


PHONE_REGEX = r"^1[3-9]\d{9}$"
OTP_CODE_REGEX = r"^\d{6}$"
QUESTIONNAIRE_VERSION_REGEX = re.compile(r"^v[1-9]\d{0,6}$", re.ASCII)
AVATAR_URL_REGEX = re.compile(r"^(?:$|https?://\S+)$", re.IGNORECASE)


class OtpSendSchema(BaseSchema):
    """POST /account/otp/send（ACC-01）：phone 必填，11 位手机号。"""

    phone = fields.String(required=True, validate=validate.Regexp(PHONE_REGEX, error="手机号格式不正确"))


class LoginSchema(BaseSchema):
    """POST /account/login（ACC-01）：phone + 6 位 code，可选设备信息。"""

    phone = fields.String(required=True, validate=validate.Regexp(PHONE_REGEX, error="手机号格式不正确"))
    code = fields.String(required=True, validate=validate.Regexp(OTP_CODE_REGEX, error="验证码须为 6 位数字"))
    device_id = fields.String(load_default=None, allow_none=True, validate=validate.Length(min=1, max=64))
    platform = fields.String(load_default="", allow_none=True, validate=validate.Length(max=16))

    @pre_load
    def normalize(self, data, **kwargs):
        if isinstance(data, dict):
            data = dict(data)
            if isinstance(data.get("device_id"), str):
                stripped = data["device_id"].strip()
                data["device_id"] = stripped or None
            if data.get("platform") is None:
                data["platform"] = ""
            elif isinstance(data.get("platform"), str):
                data["platform"] = data["platform"].strip()
        return data


class MeQuerySchema(BaseSchema):
    """GET /account/me（ACC-03）：无入参，userId 只从 JWT 取。"""


class MeUpdateSchema(BaseSchema):
    """PATCH /account/me（ACC-03）：资料白名单字段，全部可选。"""

    nickname = fields.String(validate=validate.Length(min=1, max=20))
    avatar_url = fields.String(
        validate=[
            validate.Length(max=255),
            validate.Regexp(AVATAR_URL_REGEX, error="头像链接仅支持 http:// 或 https:// 地址"),
        ]
    )
    grade = fields.String(validate=validate.Length(max=16))
    major = fields.String(validate=validate.Length(max=32))
    goal = fields.String(validate=validate.Length(max=128))

    @pre_load
    def strip_fields(self, data, **kwargs):
        if isinstance(data, dict):
            data = dict(data)
            for key in ("nickname", "avatar_url", "grade", "major", "goal"):
                if isinstance(data.get(key), str):
                    data[key] = data[key].strip()
        return data


class ProfileQuerySchema(BaseSchema):
    """GET /account/profile（ACC-06）：无入参。"""


class PrivacySchema(BaseSchema):
    """PUT /account/privacy（ACC-06）：三个隐私开关，至少传一个。"""

    show_online = fields.Boolean()
    personalized_rec = fields.Boolean()
    push_enabled = fields.Boolean()

    @validates_schema
    def require_at_least_one(self, data, **kwargs):
        if not data:
            raise ValidationError("至少传一个隐私开关")


class QuestionnaireSchema(BaseSchema):
    """POST /account/questionnaire（ACC-04 / ACC-05）：25 题答案必填。"""

    answers = fields.List(fields.Raw(), required=True, validate=validate.Length(equal=25))
    questionnaire_version = fields.String(
        validate=validate.Regexp(QUESTIONNAIRE_VERSION_REGEX, error="问卷版本号须为 v1..v9999999 格式")
    )

    @validates_schema
    def validate_answers(self, data, **kwargs):
        aggregate_answers(data["answers"])


class DevicesQuerySchema(BaseSchema):
    """GET /account/devices（ACC-07）：无入参。"""


class DeviceDeleteSchema(BaseSchema):
    """DELETE /account/devices/{id}（ACC-07，V0.2）：无入参。"""


class WechatLoginSchema(BaseSchema):
    """POST /account/wechat/login（ACC-02，V0.2 契约预留）：微信登录临时凭证与可选设备信息。"""

    code = fields.String(required=True, validate=validate.Length(min=1, max=128))
    phone_code = fields.String(load_default=None, allow_none=True, validate=validate.Length(min=1, max=128))
    device_id = fields.String(load_default=None, allow_none=True, validate=validate.Length(min=1, max=64))
    platform = fields.String(load_default="", allow_none=True, validate=validate.Length(max=16))

    @pre_load
    def normalize(self, data, **kwargs):
        if isinstance(data, dict):
            data = dict(data)
            if isinstance(data.get("code"), str):
                data["code"] = data["code"].strip()
            for key in ("phone_code", "device_id"):
                if isinstance(data.get(key), str):
                    stripped = data[key].strip()
                    data[key] = stripped or None
            if data.get("platform") is None:
                data["platform"] = ""
            elif isinstance(data.get("platform"), str):
                data["platform"] = data["platform"].strip()
        return data
