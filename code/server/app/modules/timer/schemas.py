"""timer 请求 Schema 声明（团队实现端点时在 routes 中 Schema().load() 使用）。"""

from datetime import datetime, timedelta, timezone

from marshmallow import EXCLUDE, Schema, ValidationError, fields, pre_load, validate, validates, validates_schema

from app.modules.timer.models import TimerMode


class UTCDateTimeField(fields.AwareDateTime):
    """时间字段：dump 输出 ISO8601 Z 格式，与 meta.server_time 统一。"""

    def _serialize(self, value, attr, obj, **kwargs):
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        value = value.astimezone(timezone.utc)
        return value.isoformat(timespec="seconds").replace("+00:00", "Z")


class BaseSchema(Schema):
    class Meta:
        unknown = EXCLUDE


def _clean_empty_filters(data, keys):
    """把 query 参数中 keys 指定的空串/空白串改 None（request.args 是 MultiDict，先 to_dict）。"""
    if hasattr(data, "to_dict"):
        data = data.to_dict()
    elif isinstance(data, dict):
        data = dict(data)
    else:
        return data
    for key in keys:
        val = data.get(key)
        if isinstance(val, str):
            val = val.strip()
            data[key] = val if val else None
        elif val is None:
            data[key] = None
    return data


class SessionOutSchema(BaseSchema):
    """timer_session 输出 schema（仅用于 dump，不接收前端入参）。"""

    id = fields.Integer(dump_only=True)
    user_id = fields.Integer(dump_only=True)
    mode = fields.Function(lambda obj: obj.mode.value, dump_only=True)
    planned_sec = fields.Integer(dump_only=True, allow_none=True)
    subject_tag = fields.String(dump_only=True, allow_none=True)
    status = fields.Function(lambda obj: obj.status.value, dump_only=True)
    start_at = UTCDateTimeField(dump_only=True)
    end_at = UTCDateTimeField(dump_only=True, allow_none=True)
    target_end_at = UTCDateTimeField(dump_only=True, allow_none=True)
    paused_at = UTCDateTimeField(dump_only=True, allow_none=True)
    paused_sec = fields.Integer(dump_only=True)
    duration_sec = fields.Integer(dump_only=True, allow_none=True)
    interrupted = fields.Boolean(dump_only=True)
    cutoff_by_max_duration = fields.Boolean(dump_only=True)
    interrupt_count = fields.Integer(dump_only=True)
    created_at = UTCDateTimeField(dump_only=True)
    updated_at = UTCDateTimeField(dump_only=True)


class CheckinOutSchema(BaseSchema):
    """签到输出 schema（仅 dump）。"""

    checkin_date = fields.Date(dump_only=True)
    streak = fields.Integer(dump_only=True)
    total_days = fields.Integer(dump_only=True)


class SessionCreateSchema(BaseSchema):
    """POST /timer/sessions（TMR-01）：创建会话。"""

    mode = fields.String(required=True, validate=validate.OneOf([e.value for e in TimerMode]))
    subject_tag = fields.String(allow_none=True, validate=validate.Length(max=32))
    planned_sec = fields.Integer(allow_none=True)
    target_end_at = fields.AwareDateTime(allow_none=True)

    @validates_schema
    def validate_mode_combination(self, data, **kwargs):
        """模式与字段搭配校验 + countdown 相对时间校验（晚于当前 UTC、跨度 ≤12h）。"""
        mode = data.get("mode")

        if mode == TimerMode.POMODORO.value:
            planned_sec = data.get("planned_sec")
            if planned_sec is None:
                raise ValidationError("pomodoro 模式必须传 planned_sec", "planned_sec")
            if data.get("target_end_at") is not None:
                raise ValidationError("pomodoro 模式不得传 target_end_at", "target_end_at")
            if not (300 <= planned_sec <= 7200):
                raise ValidationError("planned_sec 必须在 300~7200 之间", "planned_sec")
        elif mode == TimerMode.COUNTDOWN.value:
            target_end_at = data.get("target_end_at")
            if target_end_at is None:
                raise ValidationError("countdown 模式必须传 target_end_at", "target_end_at")
            if data.get("planned_sec") is not None:
                raise ValidationError("countdown 模式不得传 planned_sec", "planned_sec")
            now = datetime.now(timezone.utc)
            if target_end_at <= now:
                raise ValidationError("target_end_at 必须晚于当前时间", "target_end_at")
            if target_end_at - now > timedelta(hours=12):
                raise ValidationError("target_end_at 跨度不得超过 12 小时", "target_end_at")
        elif mode == TimerMode.FOCUS.value:
            if data.get("planned_sec") is not None or data.get("target_end_at") is not None:
                raise ValidationError("focus 模式不得传 planned_sec 或 target_end_at", "planned_sec")

class SessionUpdateSchema(BaseSchema):
    """PATCH /timer/sessions/{id}（TMR-01）：动作驱动，只接收 action，状态变更由 service 层处理。"""

    action = fields.String(required=True, validate=validate.OneOf(["pause", "resume", "heartbeat"]))

class CompleteSchema(BaseSchema):
    """POST /timer/sessions/{id}/complete（TMR-07）：无 body，幂等键走 Idempotency-Key 头。"""

class AbortSchema(BaseSchema):
    """POST /timer/sessions/{id}/abort（TMR-01）：无入参。"""

class ActiveSessionQuerySchema(BaseSchema):
    """GET /timer/sessions/active（TMR-08）：无入参。"""

class SessionListQuerySchema(BaseSchema):
    """GET /timer/sessions（TMR-08）：limit、subject_tag 可选。"""
    limit = fields.Integer(load_default=20, validate=validate.Range(min=1, max=50))
    subject_tag = fields.String(load_default=None, allow_none=True, validate=validate.Length(max=32))

    @pre_load
    def clean_empty_filters(self, data, **kwargs):
        return _clean_empty_filters(data, ("subject_tag",))

class StatsQuerySchema(BaseSchema):
    """GET /timer/stats（TMR-08）：range=today|week、subject_tag 可选。"""
    range = fields.String(load_default="today", validate=validate.OneOf(["today", "week"]))
    subject_tag = fields.String(load_default=None, allow_none=True, validate=validate.Length(max=32))

    @pre_load
    def clean_empty_filters(self, data, **kwargs):
        return _clean_empty_filters(data, ("subject_tag",))

class InterruptSchema(BaseSchema):
    """POST /timer/sessions/{id}/interrupt（TMR-05）：count 可选。"""
    count = fields.Integer(load_default=1, validate=validate.Range(min=1, max=99))

class MonthStatsQuerySchema(BaseSchema):
    """GET /timer/stats/month（TMR-08）：month=YYYY-MM 可选、subject_tag 可选精确筛选。"""
    month = fields.String(load_default=None, allow_none=True, validate=validate.Length(equal=7))
    subject_tag = fields.String(load_default=None, allow_none=True, validate=validate.Length(max=32))

    @pre_load
    def clean_empty_filters(self, data, **kwargs):
        return _clean_empty_filters(data, ("month", "subject_tag"))

    @validates("month")
    def validate_month(self, value):
        if value is None:
            return value
        try:
            parsed = datetime.strptime(value, "%Y-%m")
        except ValueError:
            raise ValidationError("month 格式应为 YYYY-MM", "month")
        if not (2000 <= parsed.year <= 2100):
            raise ValidationError("month 年份需在 2000-2100 之间", "month")
        return value
