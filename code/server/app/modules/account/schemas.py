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


ACCOUNT_EXPORT_MODULES = ("account", "timer", "twin", "brain", "solve", "palace")
DELETE_CONFIRM_TEXT = "确认注销"


class DataExportSchema(BaseSchema):
    """POST /account/data-export（ACC-08，V0.3 骨架）：导出格式与可选模块范围。"""

    format = fields.String(load_default="json", validate=validate.OneOf(["json"]))
    include_modules = fields.List(fields.Raw(), load_default=None, allow_none=True)

    @pre_load
    def normalize(self, data, **kwargs):
        if isinstance(data, dict):
            data = dict(data)
            raw_fmt = data.get("format")
            if raw_fmt is None:
                data["format"] = "json"
            elif isinstance(raw_fmt, str):
                cleaned = raw_fmt.strip().lower()
                data["format"] = cleaned or "json"
        return data

    @validates_schema
    def validate_modules(self, data, **kwargs):
        mods = data.get("include_modules")
        if mods is None:
            return
        if not mods:
            raise ValidationError({"include_modules": ["至少选择一个待导出模块"]})
        cleaned = []
        for item in mods:
            if not isinstance(item, str) or item.strip().lower() not in ACCOUNT_EXPORT_MODULES:
                raise ValidationError({"include_modules": [f"模块名仅支持：{', '.join(ACCOUNT_EXPORT_MODULES)}"]})
            name = item.strip().lower()
            if name not in cleaned:
                cleaned.append(name)
        data["include_modules"] = cleaned


class DataRequestListSchema(BaseSchema):
    """GET /account/data-requests（ACC-08，V0.3 骨架）：个人导出/注销申请分页查询。"""

    request_type = fields.String(load_default=None, allow_none=True, validate=validate.OneOf(["export", "delete"]))
    page = fields.Integer(load_default=1, validate=validate.Range(min=1, max=10_000))
    page_size = fields.Integer(load_default=20, validate=validate.Range(min=1, max=50))

    @pre_load
    def clean_filters(self, data, **kwargs):
        if hasattr(data, "to_dict"):
            data = data.to_dict()
        elif isinstance(data, dict):
            data = dict(data)
        else:
            return data
        raw = data.get("request_type")
        if isinstance(raw, str):
            val = raw.strip().lower()
            data["request_type"] = val or None
        return data


class DeleteRequestSchema(BaseSchema):
    """POST /account/delete-request（ACC-08，V0.3 骨架）：强制二次确认文案防误触注销。"""

    confirm_text = fields.String(required=True, validate=validate.Length(min=1, max=32))
    reason = fields.String(load_default="", allow_none=True, validate=validate.Length(max=200))

    @pre_load
    def normalize(self, data, **kwargs):
        if isinstance(data, dict):
            data = dict(data)
            if isinstance(data.get("confirm_text"), str):
                data["confirm_text"] = data["confirm_text"].strip()
            if data.get("reason") is None:
                data["reason"] = ""
            elif isinstance(data.get("reason"), str):
                data["reason"] = data["reason"].strip()
        return data

    @validates_schema
    def validate_confirm_text(self, data, **kwargs):
        if data.get("confirm_text") != DELETE_CONFIRM_TEXT:
            raise ValidationError({"confirm_text": [f"请输入「{DELETE_CONFIRM_TEXT}」以确认发起注销申请"]})


class DeleteRequestCancelSchema(BaseSchema):
    """POST /account/delete-request/cancel（ACC-08，V0.3 骨架）：撤回冷静期注销申请。"""

    reason = fields.String(load_default="", allow_none=True, validate=validate.Length(max=200))

    @pre_load
    def normalize(self, data, **kwargs):
        if isinstance(data, dict):
            data = dict(data)
            if data.get("reason") is None:
                data["reason"] = ""
            elif isinstance(data.get("reason"), str):
                data["reason"] = data["reason"].strip()
        return data
