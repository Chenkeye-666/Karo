"""los 服务层（V0.3）：提供 LOS-01 幂等事件接入/非阻断内部钩子与 LOS-02 单向学情画像读取及重放重建。"""

from datetime import timezone
import logging

from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.modules.account import service as account_service
from app.modules.los import projector, repository
from app.modules.los.models import utcnow_naive

logger = logging.getLogger(__name__)


def _normalize_utc_naive(dt):
    if dt is None:
        base = utcnow_naive()
    elif dt.tzinfo is not None:
        base = dt.astimezone(timezone.utc).replace(tzinfo=None)
    else:
        base = dt
    return base.replace(microsecond=(base.microsecond // 1000) * 1000)


def _empty_profile_dict() -> dict:
    return {
        "focus_summary": {"status": "unknown"},
        "weakness_summary": {"status": "unknown"},
        "emotion_summary": {"status": "unknown"},
        "review_summary": {"status": "unknown"},
        "last_event_id": None,
        "rebuilt_at": None,
        "updated_at": None,
    }


def ingest_event(user_id: int, payload: dict) -> tuple[dict, int]:
    """LOS-01 HTTP 端点服务：校验账号态并幂等写入学习事件，新事件返回 201、重复事件返回 200。"""
    account_service.ensure_active_user(user_id)
    occurred_naive = _normalize_utc_naive(payload.get("occurred_at"))
    event_name = payload["event_name"]
    event_id = payload["event_id"]

    try:
        with db.session.begin_nested():
            ev = repository.insert_event(
                user_id,
                event_name=event_name,
                event_id=event_id,
                source_module=payload["source_module"],
                schema_version=payload.get("schema_version") or "v1",
                payload=payload.get("payload") or {},
                occurred_at=occurred_naive,
            )
            ev_dict = ev.to_dict()
        db.session.commit()
        return {"recorded": True, "duplicate": False, "event": ev_dict}, 201
    except IntegrityError:
        existing = repository.get_event_by_dedup(user_id, event_name, event_id, for_update=True)
        if existing is None:
            db.session.rollback()
            raise
        ev_dict = existing.to_dict()
        db.session.commit()
        return {"recorded": False, "duplicate": True, "event": ev_dict}, 200
    except Exception:
        db.session.rollback()
        raise


def get_profile(user_id: int) -> dict:
    """LOS-02：只读查询本人统一学情画像投影（未建档返回全维度 unknown，绝不写库）。"""
    account_service.ensure_active_user(user_id)
    profile = repository.get_profile(user_id)
    return profile.to_dict() if profile is not None else _empty_profile_dict()


def rebuild_profile(user_id: int) -> dict:
    """LOS-02：校验账号态并基于本人 los_event 事件流重放重建统一学情画像。"""
    account_service.ensure_active_user(user_id)
    return rebuild_profile_snapshot(user_id, commit=True)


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
    now = _normalize_utc_naive(None)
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
