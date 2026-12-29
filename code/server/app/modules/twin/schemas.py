"""twin 请求 Schema 声明（团队实现端点时在 routes 中 Schema().load() 使用）。"""

from marshmallow import EXCLUDE, Schema, fields, pre_load, validate

MAX_INT64 = (1 << 63) - 1


class BaseSchema(Schema):
    class Meta:
        unknown = EXCLUDE


class TwinConfigSchema(BaseSchema):
    """POST /twin/config（TWN-02）：avatar_id 必填。"""

    avatar_id = fields.String(required=True, validate=validate.OneOf(["a1", "a2", "a3"]))


class TwinProfileQuerySchema(BaseSchema):
    """GET /twin/profile（TWN-07）：无入参。"""


class MessageListQuerySchema(BaseSchema):
    """GET /twin/messages（TWN-08）：before_id/limit 可选。"""

    before_id = fields.Integer(validate=validate.Range(min=1, max=MAX_INT64))
    limit = fields.Integer(load_default=20, validate=validate.Range(min=1, max=50))


class TwinMessageSchema(BaseSchema):
    """POST /twin/messages（TWN-03）：content 去除首尾空白后必填 1-500 字。"""

    content = fields.String(required=True, validate=validate.Length(min=1, max=500))

    @pre_load
    def strip_content(self, data, **kwargs):
        if isinstance(data, dict) and isinstance(data.get("content"), str):
            data = dict(data)
            data["content"] = data["content"].strip()
        return data


class MemorySearchSchema(BaseSchema):
    """POST /twin/memory/search（TWN-04）：query 去首尾空白必填 1-100 字，top_k 1-10 默认 5。"""

    query = fields.String(required=True, validate=validate.Length(min=1, max=100))
    top_k = fields.Integer(load_default=5, strict=True, validate=validate.Range(min=1, max=10))

    @pre_load
    def strip_query(self, data, **kwargs):
        if isinstance(data, dict) and isinstance(data.get("query"), str):
            data = dict(data)
            data["query"] = data["query"].strip()
        return data


class ProactiveQuerySchema(BaseSchema):
    """GET /twin/proactive（TWN-06）：无入参。"""


class IntimacySchema(BaseSchema):
    """POST /twin/intimacy（TWN-07）：event_type 必填。"""

    event_type = fields.String(required=True, validate=validate.OneOf(["chat", "proactive_click", "daily_login"]))


class MoodQuerySchema(BaseSchema):
    """GET /twin/mood（TWN-05）：无入参。"""


class MemoryListQuerySchema(BaseSchema):
    """GET /twin/memories（TWN-04，V0.3 骨架）：本人长期记忆管理列表分页与类型筛选。"""

    memory_type = fields.String(
        load_default=None,
        allow_none=True,
        validate=validate.OneOf(["weakness", "goal", "habit", "emotion", "fact"]),
    )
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
        raw = data.get("memory_type")
        if isinstance(raw, str):
            val = raw.strip().lower()
            data["memory_type"] = val or None
        return data
