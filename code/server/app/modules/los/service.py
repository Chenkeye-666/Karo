"""los 服务层（V0.3 骨架）：提供幂等非阻断事件写入 record_event 与单向学情画像重放重建。"""

from datetime import timezone
import logging

from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.modules.los import projector, repository
from app.modules.los.models import utcnow_naive

logger = logging.getLogger(__name__)


def _normalize_utc_naive(dt):
    if dt is None:
        return utcnow_naive()
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def record_event(
    user_id: int,
    *,
    event_name: str,
    event_id: str,
    source_module: str,
    payload: dict | None = None,
    schema_version: str = "v1",
    occurred_at=None,
    commit: bool = False,
) -> dict:
    """供内部模块或后续 LOS-01 路由安全写入幂等事件：SAVEPOINT 隔离，冲突或异常绝不反向阻断主业务。"""
    occurred_naive = _normalize_utc_naive(occurred_at)
    try:
        with db.session.begin_nested():
            ev = repository.insert_event(
                user_id,
                event_name=event_name,
                event_id=event_id,
                source_module=source_module,
                schema_version=schema_version,
                payload=payload,
                occurred_at=occurred_naive,
            )
            ev_id = ev.id
        if commit:
            db.session.commit()
        return {"recorded": True, "duplicate": False, "event_pk": ev_id}
    except IntegrityError:
        # MySQL REPEATABLE READ 下 SAVEPOINT 回滚不刷新读快照，必须用 FOR UPDATE 当前读找回已提交冲突行
        existing = repository.get_event_by_dedup(user_id, event_name, event_id, for_update=True)
        return {"recorded": False, "duplicate": True, "event_pk": existing.id if existing else None}
    except Exception:
        logger.warning("los record_event failed non-fatally: event_name=%s", event_name, exc_info=True)
        return {"recorded": False, "duplicate": False, "event_pk": None}


def rebuild_profile_snapshot(user_id: int, *, commit: bool = True) -> dict:
    """基于本人 los_event 事件流重放重建统一学情画像投影（纯 dict 返回，绝不反向写其他业务表）。"""
    # 若画像行已存在，先锁行再读事件流串行化并发重放；若并发首次建行撞唯一键则锁行重读事件流再更新
    repository.get_profile(user_id, for_update=True)
    events = repository.list_events(user_id)
    snapshot = projector.project_events(events)
    now = utcnow_naive()
    try:
        with db.session.begin_nested():
            profile = repository.upsert_profile(user_id, snapshot, now=now)
    except IntegrityError:
        repository.get_profile(user_id, for_update=True)
        snapshot = projector.project_events(repository.list_events(user_id))
        profile = repository.upsert_profile(user_id, snapshot, now=now)
    result = profile.to_dict()
    if commit:
        db.session.commit()
    return result
