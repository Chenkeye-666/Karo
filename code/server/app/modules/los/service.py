"""los 服务层（V0.3 + V1.0）：LOS-01~07 全量实现（事件汇聚、学情画像、规则决策、频控静默护栏、AI 润色降级与反馈统计）。"""

from datetime import timedelta, timezone
import logging

from sqlalchemy.exc import IntegrityError

from app.common import ai_client
from app.common.errors import ApiError
from app.extensions import db
from app.modules.account import service as account_service
from app.modules.los import evaluator, projector, repository
from app.modules.los.models import utcnow_naive
from app.modules.los.schemas import LOS_SIGNAL_TARGET_MODULES

logger = logging.getLogger(__name__)

MAX_INT64 = (1 << 63) - 1
SUFFICIENT_SAMPLE_THRESHOLD = 5

# V1.0 冻结内置 5 条决策规则字典（LOS-03/04/07 真源）
DEFAULT_LOS_RULES: tuple[dict, ...] = (
    {
        "code": "crushed_care",
        "name": "低落情绪安抚护栏",
        "description": "当最近情绪为 crushed 时发出安抚关怀信号，并抑制当日全部催学/加压信号。",
        "target_module": "twin",
        "signal_type": "emotional_care",
        "condition_config": {"emotion": "crushed", "suppress_study_signals": True},
        "cooldown_hours": 24,
        "daily_limit": 1,
        "priority": 100,
        "enabled": True,
    },
    {
        "code": "focus_high_interrupt",
        "name": "高中断专注调优",
        "description": "累计完成 ≥2 次专注且中断率 ≥50% 时，建议缩短单轮专注时长至 15–20 分钟。",
        "target_module": "timer",
        "signal_type": "focus_adjust",
        "condition_config": {"min_sessions": 2, "min_interrupt_rate": 0.5, "suggested_minutes": 15},
        "cooldown_hours": 24,
        "daily_limit": 1,
        "priority": 80,
        "enabled": True,
    },
    {
        "code": "weakness_subject_drill",
        "name": "薄弱科目错题巩固",
        "description": "新增错题数大于已掌握数且存在高频错题科目时，推荐优先重做错题或练变式题。",
        "target_module": "solve",
        "signal_type": "wrong_drill",
        "condition_config": {"require_unmastered_gap": True},
        "cooldown_hours": 24,
        "daily_limit": 1,
        "priority": 70,
        "enabled": True,
    },
    {
        "code": "flashcard_low_retention",
        "name": "闪卡记忆巩固提醒",
        "description": "闪卡复习 ≥3 次且平均自评 <3.0 时，建议优先清空今日待复习闪卡队列。",
        "target_module": "brain",
        "signal_type": "flashcard_review",
        "condition_config": {"min_flashcards_reviewed": 3, "max_avg_quality": 3.0},
        "cooldown_hours": 24,
        "daily_limit": 1,
        "priority": 65,
        "enabled": True,
    },
    {
        "code": "palace_review_nudge",
        "name": "记忆宫殿温习引导",
        "description": "已有学习活动但宫殿复习次数为 0 时，引导进入记忆宫殿复习已绑定资料。",
        "target_module": "palace",
        "signal_type": "palace_review",
        "condition_config": {"max_palace_reviews": 0},
        "cooldown_hours": 24,
        "daily_limit": 1,
        "priority": 50,
        "enabled": True,
    },
)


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


def _serialize_signal(sig, now) -> dict:
    """序列化决策信号并按只读口径投射等效过期状态（绝不在 GET 路径写库）。"""
    d = sig.to_dict()
    if sig.status in ("pending", "delivered") and sig.expires_at is not None and sig.expires_at <= now:
        d["status"] = "expired"
    return d


def get_active_signals_for_module(user_id: int, target_module: str, *, limit: int = 3) -> list[dict]:
    """跨模块只读钩子（供 timer/solve/palace/twin/brain 读取本人待消费反哺信号，仅返回纯 dict，绝不写库）。"""
    if target_module not in LOS_SIGNAL_TARGET_MODULES:
        return []
    safe_limit = max(1, min(int(limit), 10))
    now = _normalize_utc_naive(None)
    items, _, _ = repository.list_signals(
        user_id,
        target_module=target_module,
        active_only=True,
        now=now,
        page=1,
        page_size=safe_limit,
    )
    return [_serialize_signal(item, now) for item in items]


def list_rules(user_id: int) -> dict:
    """LOS-03：查询学习决策规则字典（首次冷启动自动幂等补种内置 5 条规则，已有配置绝不覆盖）。"""
    account_service.ensure_active_user(user_id)
    seeded = repository.ensure_default_rules(DEFAULT_LOS_RULES)
    rules = repository.list_rules(enabled_only=False)
    items = [r.to_dict() for r in rules]
    if seeded:
        db.session.commit()
    return {"items": items}


def evaluate_decisions(user_id: int, payload: dict, *, client_tz=None, now_utc=None) -> dict:
    """LOS-04/07：执行规则决策 + 冷却/日上限/夜间静默/crushed 护栏 + 可选 AI 建议润色（失败自动降级纯规则）。"""
    account_service.ensure_active_user(user_id)
    now = _normalize_utc_naive(now_utc)
    tz = client_tz or timezone.utc
    use_ai = bool(payload.get("use_ai", False))
    target_modules = payload.get("target_modules")

    # Phase A：确保内置规则与学情画像最新、清理过期信号、执行纯 Python 候选筛选与初轮频控（不持长锁）
    seeded = repository.ensure_default_rules(DEFAULT_LOS_RULES)
    if seeded:
        db.session.commit()

    latest_event_id = repository.get_latest_event_id(user_id)
    profile = repository.get_profile(user_id)
    if latest_event_id is not None and (profile is None or profile.last_event_id != latest_event_id):
        profile_dict = rebuild_profile_snapshot(user_id, commit=True)
    elif profile is not None:
        profile_dict = profile.to_dict()
    else:
        profile_dict = _empty_profile_dict()

    expired_cnt = repository.expire_overdue_signals(user_id, now=now)
    if expired_cnt > 0:
        db.session.commit()

    rule_dicts = [r.to_dict() for r in repository.list_rules(enabled_only=True)]
    local_date, day_start_utc, day_end_utc, is_quiet = evaluator.local_day_bounds(now, tz)

    raw_candidates, suppressed_reasons = evaluator.evaluate_rule_candidates(
        profile_dict,
        rule_dicts,
        local_date=local_date,
        target_modules=target_modules,
        is_quiet_hours=is_quiet,
    )

    max_cooldown_hours = max([24] + [int(r.get("cooldown_hours", 24)) for r in rule_dicts])
    # 回看窗口底线 50h：覆盖全球最极端时区跨度（UTC+14 到 UTC-12 计 26h + 24h），防止同 local_date dedup_key 在 Phase A 漏检白耗 LLM 额度
    lookback_hours = max(max_cooldown_hours + 1, 50)
    lookback_since = min(day_start_utc, now - timedelta(hours=lookback_hours))
    recent_signals = repository.list_recent_signals(user_id, since_utc=lookback_since)

    pre_candidates, freq_suppressed = evaluator.apply_frequency_guardrails(
        raw_candidates,
        recent_signals,
        now_utc=now,
        local_day_start_utc=day_start_utc,
        local_day_end_utc=day_end_utc,
    )
    for reason in freq_suppressed:
        if reason not in suppressed_reasons:
            suppressed_reasons.append(reason)

    fallback_to_rule = False

    # 无候选信号时直接返回，绝不调用 LLM 或消耗 AI 额度
    if not pre_candidates:
        active = repository.list_active_signals(user_id, target_modules=target_modules, now=now, limit=20)
        return {
            "generated": [],
            "active_signals": [_serialize_signal(sig, now) for sig in active],
            "suppressed_reasons": suppressed_reasons,
            "fallback_to_rule": False,
        }

    # Phase B：可选 AI 建议润色（调 LLM 前先释放 DB 连接池；任何异常/超额/禁词均无感降级纯规则）
    if use_ai:
        messages = evaluator.build_ai_polish_messages(profile_dict, pre_candidates)
        db.session.remove()
        try:
            raw_reply = ai_client.complete_chat(
                messages,
                user_id=user_id,
                client_tz=tz,
                mock_reply=lambda: evaluator.build_mock_ai_reply(pre_candidates),
                temperature=0.4,
                max_tokens=600,
            )
            polished = evaluator.parse_ai_polish_response(raw_reply, pre_candidates)
            if not polished:
                fallback_to_rule = True
            else:
                for cand in pre_candidates:
                    rewritten = polished.get(cand["rule_code"])
                    if rewritten is not None:
                        cand["title"], cand["content"] = rewritten
                        cand["source"] = "ai"
                    else:
                        fallback_to_rule = True
        except (ApiError, Exception) as exc:
            logger.warning("los AI polish failed, falling back to pure rules: user_id=%s err=%s", user_id, exc)
            fallback_to_rule = True

    # Phase C：锁本人 los_profile 行串行化并发评估、锁内重核频控、SAVEPOINT 幂等落库
    generated_dicts: list[dict] = []
    try:
        repository.get_profile(user_id, for_update=True)
        fresh_recent = repository.list_recent_signals(user_id, since_utc=lookback_since)
        final_candidates, lock_suppressed = evaluator.apply_frequency_guardrails(
            pre_candidates,
            fresh_recent,
            now_utc=now,
            local_day_start_utc=day_start_utc,
            local_day_end_utc=day_end_utc,
        )
        for reason in lock_suppressed:
            if reason not in suppressed_reasons:
                suppressed_reasons.append(reason)

        expires_at = now + timedelta(hours=evaluator.SIGNAL_TTL_HOURS)
        for cand in final_candidates:
            try:
                with db.session.begin_nested():
                    sig = repository.insert_signal(
                        user_id,
                        rule_code=cand["rule_code"],
                        source=cand["source"],
                        target_module=cand["target_module"],
                        signal_type=cand["signal_type"],
                        title=cand["title"],
                        content=cand["content"],
                        action_payload=cand["action_payload"],
                        evidence=cand["evidence"],
                        priority=cand["priority"],
                        dedup_key=cand["dedup_key"],
                        expires_at=expires_at,
                        now=now,
                    )
                    generated_dicts.append(_serialize_signal(sig, now))
            except IntegrityError:
                reason = f"rule_daily_limit:{cand['rule_code']}"
                if reason not in suppressed_reasons:
                    suppressed_reasons.append(reason)

        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    active = repository.list_active_signals(user_id, target_modules=target_modules, now=now, limit=20)
    return {
        "generated": generated_dicts,
        "active_signals": [_serialize_signal(sig, now) for sig in active],
        "suppressed_reasons": suppressed_reasons,
        "fallback_to_rule": fallback_to_rule,
    }


def list_signals(user_id: int, params: dict, *, now_utc=None) -> dict:
    """LOS-05：纯只读分页查询本人决策信号列表（支持 target_module / status / active_only）。"""
    account_service.ensure_active_user(user_id)
    now = _normalize_utc_naive(now_utc)
    items, total, pending_count = repository.list_signals(
        user_id,
        target_module=params.get("target_module"),
        status=params.get("status"),
        active_only=bool(params.get("active_only", False)),
        now=now,
        page=params["page"],
        page_size=params["page_size"],
    )
    return {
        "items": [_serialize_signal(item, now) for item in items],
        "total": total,
        "pending_count": pending_count,
        "page": params["page"],
    }


def submit_signal_feedback(user_id: int, signal_id: int, payload: dict, *, now_utc=None) -> dict:
    """LOS-06：提交信号采纳/忽略/完成反馈（FOR UPDATE 锁行校验状态机，终态或冲突返回 409 LOS_SIGNAL_CONFLICT）。"""
    account_service.ensure_active_user(user_id)
    if signal_id < 1 or signal_id > MAX_INT64:
        raise ApiError("NOT_FOUND", "决策信号不存在或不属于当前用户", 404)

    now = _normalize_utc_naive(now_utc)
    action = payload["action"]
    note = payload.get("note") or ""

    try:
        sig = repository.get_signal_by_id(user_id, signal_id, for_update=True)
        if sig is None:
            db.session.rollback()
            raise ApiError("NOT_FOUND", "决策信号不存在或不属于当前用户", 404)

        effective_status = sig.status
        if sig.status in ("pending", "delivered") and sig.expires_at is not None and sig.expires_at <= now:
            effective_status = "expired"

        allowed = False
        if effective_status in ("pending", "delivered"):
            allowed = action in ("accepted", "dismissed", "completed")
        elif effective_status == "accepted":
            allowed = action == "completed"

        if not allowed:
            db.session.rollback()
            raise ApiError("LOS_SIGNAL_CONFLICT", f"该决策信号当前状态（{effective_status}）不支持提交 {action} 反馈", 409)

        sig.status = action
        if sig.delivered_at is None:
            sig.delivered_at = now
        sig.updated_at = now

        fb = repository.upsert_signal_feedback(user_id, signal_id, action=action, note=note, now=now)
        sig_dict = sig.to_dict()
        fb_dict = fb.to_dict()
        db.session.commit()
    except ApiError:
        raise
    except Exception:
        db.session.rollback()
        raise

    return {"signal": sig_dict, "feedback": fb_dict}


def get_signal_stats(user_id: int, params: dict, *, now_utc=None) -> dict:
    """LOS-06：纯只读统计窗口内信号采纳与完成闭环效果（样本数 <5 显式标 sufficient_sample=false）。"""
    account_service.ensure_active_user(user_id)
    now = _normalize_utc_naive(now_utc)
    days = int(params["days"])
    since_utc = now - timedelta(days=days)
    signals = repository.list_signals_since(user_id, since_utc=since_utc)

    total = len(signals)
    accepted_count = 0
    completed_count = 0
    dismissed_count = 0
    by_module: dict[str, dict] = {}
    by_rule: dict[str, dict] = {}

    for sig in signals:
        st = sig.status
        is_completed = st == "completed"
        is_accepted = st in ("accepted", "completed")
        is_dismissed = st == "dismissed"

        if is_accepted:
            accepted_count += 1
        if is_completed:
            completed_count += 1
        if is_dismissed:
            dismissed_count += 1

        for bucket_map, key in ((by_module, sig.target_module), (by_rule, sig.rule_code)):
            entry = bucket_map.setdefault(
                key,
                {"total": 0, "accepted": 0, "completed": 0, "dismissed": 0},
            )
            entry["total"] += 1
            if is_accepted:
                entry["accepted"] += 1
            if is_completed:
                entry["completed"] += 1
            if is_dismissed:
                entry["dismissed"] += 1

    def _finalize(bucket_map: dict[str, dict]) -> dict[str, dict]:
        out = {}
        for k in sorted(bucket_map):
            e = bucket_map[k]
            t = e["total"]
            out[k] = {
                **e,
                "adoption_rate": round(e["accepted"] / t, 4) if t > 0 else None,
            }
        return out

    return {
        "days": days,
        "total_signals": total,
        "accepted_count": accepted_count,
        "completed_count": completed_count,
        "dismissed_count": dismissed_count,
        "adoption_rate": round(accepted_count / total, 4) if total > 0 else None,
        "completion_rate": round(completed_count / total, 4) if total > 0 else None,
        "sufficient_sample": total >= SUFFICIENT_SAMPLE_THRESHOLD,
        "by_module": _finalize(by_module),
        "by_rule": _finalize(by_rule),
    }
