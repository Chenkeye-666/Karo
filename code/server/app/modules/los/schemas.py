"""los 请求 Schema 声明：严格校验事件名、来源模块、幂等键、版本与 payload 大小上限。"""

from datetime import datetime, timedelta, timezone
import json
import re

from marshmallow import EXCLUDE, Schema, ValidationError, fields, pre_load, validate, validates_schema

LOS_SOURCE_MODULES = ("account", "timer", "twin", "brain", "solve", "palace")
LOS_SIGNAL_TARGET_MODULES = ("twin", "timer", "brain", "solve", "palace")
LOS_SIGNAL_STATUSES = ("pending", "delivered", "accepted", "dismissed", "completed", "expired")
LOS_FEEDBACK_ACTIONS = ("accepted", "dismissed", "completed")
EVENT_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,20}\.[a-z][a-z0-9_]{1,40}$", re.ASCII)
EVENT_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$", re.ASCII)
SCHEMA_VERSION_RE = re.compile(r"^v[1-9]\d{0,3}$", re.ASCII)
MAX_PAYLOAD_BYTES = 8192
MAX_PAGE = 10_000
MIN_EVENT_YEAR = 2020
MAX_FUTURE_SKEW_SECONDS = 300


class BaseSchema(Schema):
    class Meta:
        unknown = EXCLUDE


class LosEventCreateSchema(BaseSchema):
    """POST /los/events（LOS-01，V0.3 骨架）：幂等接入学习领域事件。"""

    event_name = fields.String(
        required=True,
        validate=[
            validate.Length(min=3, max=64),
            validate.Regexp(EVENT_NAME_RE, error="event_name 须为 <module>.<action> 小写点分格式"),
        ],
    )
    event_id = fields.String(
        required=True,
        validate=[
            validate.Length(min=1, max=64),
            validate.Regexp(EVENT_ID_RE, error="event_id 仅允许 1-64 位字母数字及 . _ : -"),
        ],
    )
    source_module = fields.String(required=True, validate=validate.OneOf(LOS_SOURCE_MODULES))
    schema_version = fields.String(
        load_default="v1",
        validate=validate.Regexp(SCHEMA_VERSION_RE, error="schema_version 须为 v1..v9999 格式"),
    )
    payload = fields.Dict(keys=fields.String(), values=fields.Raw(), load_default=dict)
    occurred_at = fields.DateTime(load_default=None, allow_none=True)

    @pre_load
    def normalize(self, data, **kwargs):
        if isinstance(data, dict):
            data = dict(data)
            for key in ("event_name", "event_id", "source_module", "schema_version"):
                if isinstance(data.get(key), str):
                    data[key] = data[key].strip()
            if data.get("payload") is None:
                data["payload"] = {}
            raw_occ = data.get("occurred_at")
            if isinstance(raw_occ, str) and not raw_occ.strip():
                data["occurred_at"] = None
        return data

    @validates_schema
    def validate_event_invariants(self, data, **kwargs):
        ev_name = data.get("event_name") or ""
        src = data.get("source_module") or ""
        if ev_name and src and ev_name.split(".", 1)[0] != src:
            raise ValidationError({"event_name": [f"event_name 前缀必须与 source_module ({src}) 一致"]})
        occ = data.get("occurred_at")
        if occ is not None:
            occ_utc = occ.astimezone(timezone.utc) if occ.tzinfo is not None else occ.replace(tzinfo=timezone.utc)
            now_utc = datetime.now(timezone.utc)
            if occ_utc.year < MIN_EVENT_YEAR or occ_utc > now_utc + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
                raise ValidationError({"occurred_at": ["occurred_at 超出允许时间范围（不可早于 2020 年或明显超前当前时间）"]})
        payload = data.get("payload") or {}
        try:
            encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        except (TypeError, ValueError):
            raise ValidationError({"payload": ["payload 必须为不含 NaN/Infinity 的标准 JSON 对象"]}) from None
        if len(encoded) > MAX_PAYLOAD_BYTES:
            raise ValidationError({"payload": [f"payload 序列化体积不能超过 {MAX_PAYLOAD_BYTES} 字节"]})


class LosEvaluateSchema(BaseSchema):
    """POST /los/decisions/evaluate（LOS-04/07，V1.0 冻结契约）：触发决策评估。"""

    use_ai = fields.Boolean(load_default=False)
    target_modules = fields.List(fields.Raw(), load_default=None, allow_none=True)

    @validates_schema
    def validate_targets(self, data, **kwargs):
        raw = data.get("target_modules")
        if raw is None:
            return
        if not raw:
            raise ValidationError({"target_modules": ["target_modules 不可为空列表"]})
        cleaned = []
        for item in raw:
            if not isinstance(item, str) or item.strip() not in LOS_SIGNAL_TARGET_MODULES:
                raise ValidationError({"target_modules": [f"target_modules 仅支持 {list(LOS_SIGNAL_TARGET_MODULES)}"]})
            val = item.strip()
            if val not in cleaned:
                cleaned.append(val)
        data["target_modules"] = cleaned


class LosSignalListSchema(BaseSchema):
    """GET /los/signals（LOS-05，V1.0 冻结契约）：按目标模块/状态分页查询决策信号。"""

    target_module = fields.String(load_default=None, allow_none=True, validate=validate.OneOf(LOS_SIGNAL_TARGET_MODULES))
    status = fields.String(load_default=None, allow_none=True, validate=validate.OneOf(LOS_SIGNAL_STATUSES))
    active_only = fields.Boolean(load_default=False)
    page = fields.Integer(load_default=1, validate=validate.Range(min=1, max=MAX_PAGE))
    page_size = fields.Integer(load_default=20, validate=validate.Range(min=1, max=50))

    @pre_load
    def clean_filters(self, data, **kwargs):
        if hasattr(data, "to_dict"):
            data = data.to_dict()
        elif isinstance(data, dict):
            data = dict(data)
        else:
            return data
        for key in ("target_module", "status"):
            val = data.get(key)
            if isinstance(val, str):
                s = val.strip()
                data[key] = s if s else None
        raw_active = data.get("active_only")
        if raw_active is None or (isinstance(raw_active, str) and not raw_active.strip()):
            data["active_only"] = False
        return data


class LosSignalFeedbackSchema(BaseSchema):
    """POST /los/signals/{id}/feedback（LOS-06，V1.0 冻结契约）：提交采纳/忽略/完成反馈。"""

    action = fields.String(required=True, validate=validate.OneOf(LOS_FEEDBACK_ACTIONS))
    note = fields.String(load_default="", allow_none=True, validate=validate.Length(max=200))

    @pre_load
    def normalize(self, data, **kwargs):
        if isinstance(data, dict):
            data = dict(data)
            if isinstance(data.get("action"), str):
                data["action"] = data["action"].strip().lower()
            raw_note = data.get("note")
            if raw_note is None:
                data["note"] = ""
            elif isinstance(raw_note, str):
                data["note"] = raw_note.strip()
        return data


class LosStatsQuerySchema(BaseSchema):
    """GET /los/stats（LOS-06，V1.0 冻结契约）：统计窗口内信号采纳与完成闭环效果。"""

    days = fields.Integer(load_default=30, validate=validate.Range(min=1, max=90))

    @pre_load
    def clean_query(self, data, **kwargs):
        if hasattr(data, "to_dict"):
            data = data.to_dict()
        elif isinstance(data, dict):
            data = dict(data)
        else:
            return data
        raw_days = data.get("days")
        if isinstance(raw_days, str) and not raw_days.strip():
            data.pop("days", None)
        return data
