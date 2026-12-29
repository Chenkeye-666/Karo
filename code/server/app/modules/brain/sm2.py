"""BRN-08 纯 Python SM-2 间隔重复调度算法（零外部依赖，确定性整数精度存储）。

约定：
- ease_factor 在库内按 ×100 存为 INT（250 表示 2.50，下限 130=1.30，上限 300=3.00），
  避免 SQLite/MySQL 浮点精度漂移与双库列类型差异；
- interval_days 封顶 365 天，防长期连击导致整型或 datetime 溢出；
- quality ∈ {0, 1, 2, 3, 4, 5}（严格整数，拒绝 bool）；<3 视为遗忘重置 repetitions=0、interval_days=1。
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

MIN_EASE_X100 = 130
DEFAULT_EASE_X100 = 250
MAX_EASE_X100 = 300
MAX_INTERVAL_DAYS = 365


@dataclass(frozen=True)
class SM2Result:
    repetitions: int
    interval_days: int
    ease_factor_x100: int
    due_at: datetime

    @property
    def ease_factor(self) -> float:
        return round(self.ease_factor_x100 / 100.0, 2)


def _normalize_utc_naive(now_utc: datetime | None) -> datetime:
    if now_utc is None:
        dt = datetime.now(timezone.utc).replace(tzinfo=None)
    elif now_utc.tzinfo is not None:
        dt = now_utc.astimezone(timezone.utc).replace(tzinfo=None)
    else:
        dt = now_utc
    # 向下截断至毫秒精度，与 MySQL DATETIME(3) 保持双库一致
    return dt.replace(microsecond=(dt.microsecond // 1000) * 1000)


def schedule_next_review(
    quality: int,
    *,
    repetitions: int = 0,
    interval_days: int = 0,
    ease_factor_x100: int = DEFAULT_EASE_X100,
    now_utc: datetime | None = None,
) -> SM2Result:
    """根据本次回忆评分 quality(0..5) 计算下一次 SM-2 调度状态。"""
    if isinstance(quality, bool) or not isinstance(quality, int) or not (0 <= quality <= 5):
        raise ValueError("quality 必须为 0..5 的整数")

    reps = max(0, int(repetitions))
    prev_interval = max(0, int(interval_days))
    ef = max(MIN_EASE_X100, min(MAX_EASE_X100, int(ease_factor_x100))) / 100.0

    # SM-2 经典难度因子更新：EF' = EF + (0.1 - (5 - q) * (0.08 + (5 - q) * 0.02))
    delta = 0.1 - (5 - quality) * (0.08 + (5 - quality) * 0.02)
    next_ease_x100 = max(MIN_EASE_X100, min(MAX_EASE_X100, int(round((ef + delta) * 100))))

    if quality < 3:
        next_reps = 0
        next_interval = 1
    else:
        if reps == 0:
            next_interval = 1
        elif reps == 1:
            next_interval = 6
        else:
            next_interval = max(1, int(round(max(prev_interval, 1) * (next_ease_x100 / 100.0))))
        next_interval = min(MAX_INTERVAL_DAYS, next_interval)
        next_reps = reps + 1

    base_utc = _normalize_utc_naive(now_utc)
    return SM2Result(
        repetitions=next_reps,
        interval_days=next_interval,
        ease_factor_x100=next_ease_x100,
        due_at=base_utc + timedelta(days=next_interval),
    )
