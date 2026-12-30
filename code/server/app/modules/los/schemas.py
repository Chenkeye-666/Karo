"""los 请求 Schema 声明：严格校验事件名、来源模块、幂等键、版本与 payload 大小上限。"""

from datetime import datetime, timedelta, timezone
import json
import re

from marshmallow import EXCLUDE, Schema, ValidationError, fields, pre_load, validate, validates_schema

LOS_SOURCE_MODULES = ("account", "timer", "twin", "brain", "solve", "palace")
EVENT_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,20}\.[a-z][a-z0-9_]{1,40}$", re.ASCII)
EVENT_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$", re.ASCII)
SCHEMA_VERSION_RE = re.compile(r"^v[1-9]\d{0,3}$", re.ASCII)
MAX_PAYLOAD_BYTES = 8192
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
