"""timer 请求 Schema 声明（团队实现端点时在 routes 中 Schema().load() 使用）。"""

from marshmallow import EXCLUDE, Schema, ValidationError, fields, validate, validates_schema

from app.modules.timer.models import TimerMode


class BaseSchema(Schema):
    class Meta:
        unknown = EXCLUDE


class SessionOutSchema(BaseSchema):
    """timer_session 输出 schema（仅用于 dump，不接收前端入参）。"""

    id = fields.Integer(dump_only=True)
    user_id = fields.Integer(dump_only=True)
    mode = fields.Function(lambda obj: obj.mode.value, dump_only=True)
    subject_tag = fields.String(dump_only=True, allow_none=True)
    status = fields.Function(lambda obj: obj.status.value, dump_only=True)
    start_at = fields.AwareDateTime(dump_only=True)
    end_at = fields.AwareDateTime(dump_only=True, allow_none=True)
    target_end_at = fields.AwareDateTime(dump_only=True, allow_none=True)
    paused_at = fields.AwareDateTime(dump_only=True, allow_none=True)
    paused_sec = fields.Integer(dump_only=True)
    duration_sec = fields.Integer(dump_only=True, allow_none=True)
    interrupted = fields.Boolean(dump_only=True)
    interrupt_count = fields.Integer(dump_only=True)
    created_at = fields.AwareDateTime(dump_only=True)
    updated_at = fields.AwareDateTime(dump_only=True)


class SessionCreateSchema(BaseSchema):
    """POST /timer/sessions（TMR-01）：创建会话。"""

    mode = fields.String(required=True, validate=validate.OneOf([e.value for e in TimerMode]))
    subject_tag = fields.String(allow_none=True, validate=validate.Length(max=32))
    planned_sec = fields.Integer(allow_none=True)
    target_end_at = fields.AwareDateTime(allow_none=True)

    @validates_schema
    def validate_mode_combination(self, data, **kwargs):
        """模式与字段搭配校验；相对时间校验归 service 层。"""
        mode = data.get("mode")

        if mode == TimerMode.POMODORO.value:
            planned_sec = data.get("planned_sec")
            if planned_sec is None:
                raise ValidationError("pomodoro 模式必须传 planned_sec", "planned_sec")
            if "target_end_at" in data:
                raise ValidationError("pomodoro 模式不得传 target_end_at", "target_end_at")
            if not (300 <= planned_sec <= 7200):
                raise ValidationError("planned_sec 必须在 300~7200 之间", "planned_sec")
        elif mode == TimerMode.COUNTDOWN.value:
            if "target_end_at" not in data:
                raise ValidationError("countdown 模式必须传 target_end_at", "target_end_at")
            if "planned_sec" in data:
                raise ValidationError("countdown 模式不得传 planned_sec", "planned_sec")
        elif mode == TimerMode.FOCUS.value:
            if "planned_sec" in data or "target_end_at" in data:
                raise ValidationError("focus 模式不得传 planned_sec 或 target_end_at", "planned_sec")

        # 相对时间校验（target_end_at 晚于当前 UTC、跨度 ≤12h）归 service 层，待 service 复核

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
    """GET /timer/sessions（TMR-08）：limit 可选。"""
    limit = fields.Integer(load_default=20, validate=validate.Range(min=1, max=50))

class StatsQuerySchema(BaseSchema):
    """GET /timer/stats（TMR-08）：range=today|week。"""
    range = fields.String(load_default="today", validate=validate.OneOf(["today", "week"]))

class InterruptSchema(BaseSchema):
    """POST /timer/sessions/{id}/interrupt（TMR-05）：count 可选。"""
    count = fields.Integer(load_default=1, validate=validate.Range(min=1, max=99))

class MonthStatsQuerySchema(BaseSchema):
    """GET /timer/stats/month（TMR-08）：month=YYYY-MM 可选。"""
    month = fields.String(validate=validate.Length(equal=7))
