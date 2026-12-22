"""twin 服务层：全部 10 个端点（TWN-01~08，含 V0.3 长期记忆检索/管理与主动关怀）已实现。"""

from datetime import datetime, timedelta, timezone
import re

from sqlalchemy.exc import IntegrityError

from app.common import ai_client
from app.common.errors import ApiError
from app.common.response import iso_utc
from app.common.streaming import ndjson_delta, ndjson_done
from app.extensions import db
from app.modules.account import service as account_service
from app.modules.twin import memory as memory_engine
from app.modules.twin import repository
from app.modules.twin.models import utcnow_naive

DEFAULT_AVATAR_ID = "a1"
MAX_INT64 = (1 << 63) - 1
TWIN_CHAT_MAX_TOKENS = 2048
TWIN_MEMORY_CHAT_TOP_K = 5
PROACTIVE_DAILY_LIMIT = 2
PROACTIVE_COOLDOWN_HOURS = 24
PROACTIVE_INACTIVE_HOURS = 24
PROACTIVE_ACTIVE_START_MINUTE = 7 * 60 + 30   # 07:30
PROACTIVE_ACTIVE_END_MINUTE = 22 * 60 + 30    # 22:30

AVATAR_PRESETS = {
    "a1": {
        "id": "a1",
        "label": "星空学者",
        "style": "沉稳理性、善于拆解知识框架和归纳错因",
        "catchphrases": ["我们先把关键步骤拆开来看。", "抓主干，细节一步一步核对。"],
    },
    "a2": {
        "id": "a2",
        "label": "海边同桌",
        "style": "温暖松弛、善于情绪安抚与节奏陪伴",
        "catchphrases": ["别慌，先把呼吸放慢，我们一起看这一题。", "今天能坐下来学就已经很棒了。"],
    },
    "a3": {
        "id": "a3",
        "label": "森林伙伴",
        "style": "元气务实、善于切分 10 分钟小目标并即时鼓励",
        "catchphrases": ["先攻克最小的一步，马上就能找到手感！", "做完这一个小任务就给自己记一功。"],
    },
}

INTIMACY_EVENT_POINTS = {
    "chat": 2,
    "daily_login": 3,
    "proactive_click": 5,
}

INTIMACY_LEVELS = (
    (120, 4, "灵魂学伴"),
    (60, 3, "并肩战友"),
    (20, 2, "默契搭子"),
    (0, 1, "初识同桌"),
)

_CRUSHED_KEYWORDS = ("崩溃", "想放弃", "放弃", "学不进去", "太难了", "受不了", "完蛋", "好累", "撑不住", "哭")
_ANXIOUS_KEYWORDS = (
    "焦虑",
    "紧张",
    "担心",
    "来不及",
    "卡住",
    "慌",
    "怕考不好",
    "记不住",
    "总是忘",
    "忘了",
    "做错",
    "全错",
    "总错",
    "老错",
)
_HAPPY_KEYWORDS = ("搞定", "做出来了", "开心", "太棒", "进步", "满分", "拿捏", "学会了", "通过", "完成了")

# 直接修饰关键词的否定前缀（不跨标点），防止“绝不放弃”“没做错”“不开心”等否定句误触发情绪分类
_NEGATION_PREFIX_RE = re.compile(r"(?:绝不|决不|毫不|并不|不会|不想|不要|不用|不必|不再|没有|未曾|别|没|未|非|无|不)$")


def _has_unnegated_keyword(content: str, keywords: tuple[str, ...]) -> bool:
    for kw in keywords:
        start = 0
        while True:
            pos = content.find(kw, start)
            if pos < 0:
                break
            prefix = content[max(0, pos - 4) : pos].rstrip()
            if not _NEGATION_PREFIX_RE.search(prefix):
                return True
            start = pos + len(kw)
    return False

_EMOTION_GUIDANCE = {
    "crushed": "用户当前情绪低落或疲惫：先共情安抚，绝对不要催促或施压，只给一个极低门槛的 5 分钟小动作。",
    "anxious": "用户当前有些焦虑或卡壳：先稳住情绪，把问题拆成 2–3 个清晰可执行的小步骤。",
    "happy": "用户当前状态积极：真诚肯定他的进展，并顺势建议一个轻量的巩固动作。",
    "calm": "用户当前情绪平稳：保持温和清晰、结构化且简洁的备考陪伴风格。",
}

_EMOTION_META = {
    "crushed": {"label": "低落疲惫", "tone": "empathy", "reduce_push": True},
    "anxious": {"label": "焦虑卡壳", "tone": "encourage", "reduce_push": False},
    "happy": {"label": "积极开心", "tone": "celebrate", "reduce_push": False},
    "calm": {"label": "平静平稳", "tone": "calm", "reduce_push": False},
}


def _local_today_bounds(client_tz=None) -> tuple[str, datetime, datetime]:
    """按客户端时区返回 (YYYY-MM-DD, 当日零点 UTC naive, 次日零点 UTC naive)。"""
    tz = client_tz or timezone.utc
    today = datetime.now(tz).date()
    tomorrow = today + timedelta(days=1)
    start_utc = datetime(today.year, today.month, today.day, tzinfo=tz).astimezone(timezone.utc).replace(tzinfo=None)
    end_utc = (
        datetime(tomorrow.year, tomorrow.month, tomorrow.day, tzinfo=tz)
        .astimezone(timezone.utc)
        .replace(tzinfo=None)
    )
    return today.isoformat(), start_utc, end_utc


def _clean_prompt_field(text: str, fallback: str, max_len: int = 80) -> str:
    cleaned = re.sub(r"[\r\n\t\x00-\x1f\x7f]+", " ", str(text or "")).strip()
    return cleaned[:max_len] if cleaned else fallback


def compute_level(intimacy: int) -> tuple[int, str]:
    """根据亲密度计算等级与称号。"""
    score = max(int(intimacy or 0), 0)
    for threshold, level, title in INTIMACY_LEVELS:
        if score >= threshold:
            return level, title
    return 1, "初识同桌"


def detect_emotion(text: str) -> tuple[str, str]:
    """TWN-05：轻量情绪识别与语气策略（忽略直接否定前缀，低置信度默认 calm）。"""
    content = (text or "").strip()
    if _has_unnegated_keyword(content, _CRUSHED_KEYWORDS):
        return "crushed", _EMOTION_GUIDANCE["crushed"]
    if _has_unnegated_keyword(content, _ANXIOUS_KEYWORDS):
        return "anxious", _EMOTION_GUIDANCE["anxious"]
    if _has_unnegated_keyword(content, _HAPPY_KEYWORDS):
        return "happy", _EMOTION_GUIDANCE["happy"]
    return "calm", _EMOTION_GUIDANCE["calm"]


def _derive_persona_from_portrait(portrait: dict, avatar_id: str) -> dict:
    """TWN-01：复用 account 问卷画像派生学伴人格/薄弱项/口头禅（未填问卷给默认值）。"""
    profile_data = (portrait or {}).get("profile") or {}
    personality = list(profile_data.get("personality") or [])
    weakness = list(profile_data.get("weakness") or [])
    if not personality:
        personality = ["温和陪伴", "结构化引导"]
    preset = AVATAR_PRESETS.get(avatar_id, AVATAR_PRESETS[DEFAULT_AVATAR_ID])
    return {
        "personality": personality,
        "weakness": weakness,
        "catchphrases": list(preset["catchphrases"]),
    }


def _serialize_profile(profile, portrait: dict) -> dict:
    avatar_id = profile.avatar_id if profile is not None else DEFAULT_AVATAR_ID
    if avatar_id not in AVATAR_PRESETS:
        avatar_id = DEFAULT_AVATAR_ID
    preset = AVATAR_PRESETS[avatar_id]
    intimacy = int(profile.intimacy) if profile is not None else 0
    level, level_title = compute_level(intimacy)
    derived = _derive_persona_from_portrait(portrait, avatar_id)
    raw_emotion = (profile.emotion if profile is not None else "calm") or "calm"
    emotion = raw_emotion if raw_emotion in _EMOTION_META else "calm"

    return {
        "avatar_id": avatar_id,
        "avatar_label": preset["label"],
        "intimacy": intimacy,
        "level": level,
        "level_title": level_title,
        "emotion": emotion,
        "personality": derived["personality"],
        "weakness": derived["weakness"],
        "catchphrases": list((profile.catchphrases if profile is not None else None) or derived["catchphrases"]),
    }


def _apply_profile_fields(profile, derived: dict, avatar_id: str | None, target_avatar: str):
    if avatar_id is not None:
        profile.avatar_id = target_avatar
        profile.catchphrases = derived["catchphrases"]
    profile.personality = derived["personality"]
    profile.weakness = derived["weakness"]
    profile.updated_at = utcnow_naive()
    return profile


def _get_or_create_profile(user_id: int, portrait: dict, *, avatar_id: str | None = None):
    """确保 twin_profile 存在（不 commit，由调用方统一提交；兼容 MySQL REPEATABLE READ 并发首建）。"""
    profile = repository.get_twin_profile(user_id)
    target_avatar = avatar_id or (profile.avatar_id if profile is not None else DEFAULT_AVATAR_ID)
    if target_avatar not in AVATAR_PRESETS:
        target_avatar = DEFAULT_AVATAR_ID
    derived = _derive_persona_from_portrait(portrait, target_avatar)

    if profile is not None:
        return _apply_profile_fields(profile, derived, avatar_id, target_avatar)

    try:
        with db.session.begin_nested():
            return repository.create_twin_profile(
                user_id,
                avatar_id=target_avatar,
                personality=derived["personality"],
                catchphrases=derived["catchphrases"],
                weakness=derived["weakness"],
                emotion="calm",
                intimacy=0,
                mood_today="",
            )
    except IntegrityError:
        # MySQL REPEATABLE READ 下 SAVEPOINT 回滚不刷新读快照，必须走当前读（FOR UPDATE）或回滚重读
        profile = repository.get_twin_profile(user_id, for_update=True)
        if profile is None:
            db.session.rollback()
            profile = repository.get_twin_profile(user_id)
        if profile is None:
            raise
        return _apply_profile_fields(profile, derived, avatar_id, target_avatar)


def select_avatar(user_id: int, payload: dict) -> dict:
    """TWN-02：形象选择 upsert（覆盖 avatar_id，保留 intimacy 与 emotion）。"""
    portrait = account_service.get_portrait_snapshot(user_id)
    avatar_id = payload["avatar_id"]
    profile = _get_or_create_profile(user_id, portrait, avatar_id=avatar_id)
    db.session.commit()
    return _serialize_profile(profile, portrait)


def get_profile(user_id: int) -> dict:
    """TWN-07 + TWN-01：读取学伴资料与亲密度；未选形象时返回默认 avatar_id='a1'、intimacy=0。"""
    portrait = account_service.get_portrait_snapshot(user_id)
    profile = repository.get_twin_profile(user_id)
    return _serialize_profile(profile, portrait)


def list_messages(user_id: int, params: dict) -> dict:
    """TWN-08：按 id 倒序游标分页返回历史对话。"""
    account_service.ensure_active_user(user_id)
    items, next_before_id = repository.list_twin_messages(
        user_id,
        before_id=params.get("before_id"),
        limit=params["limit"],
    )
    return {
        "items": [msg.to_dict() for msg in items],
        "next_before_id": next_before_id,
    }


def _privacy_flag(portrait: dict, key: str, default: bool = True) -> bool:
    profile = (portrait or {}).get("profile") or {}
    privacy = profile.get("privacy") or {}
    if key not in privacy:
        return default
    return bool(privacy[key])


def _build_llm_messages(
    portrait: dict,
    avatar_id: str,
    emotion: str,
    tone_guidance: str,
    history_items: list[dict],
    content: str,
    recalled_memories: list[dict] | None = None,
) -> list[dict]:
    preset = AVATAR_PRESETS.get(avatar_id, AVATAR_PRESETS[DEFAULT_AVATAR_ID])
    user_info = (portrait or {}).get("user") or {}
    profile_info = (portrait or {}).get("profile") or {}
    nickname = _clean_prompt_field(user_info.get("nickname"), "同学", max_len=24)
    goal = _clean_prompt_field(user_info.get("goal"), "备考提分", max_len=128)
    habits = "、".join(profile_info.get("habits") or []) or "待了解"
    weakness = "、".join(profile_info.get("weakness") or []) or "待了解"
    memory_block = memory_engine.build_memory_context_block(recalled_memories or [])

    system_prompt = (
        f"你是 Karo 学习 OS 的数字学伴「{preset['label']}」，风格：{preset['style']}。"
        f"你的陪伴对象是「{nickname}」，备考目标：{goal}；学习习惯：{habits}；薄弱点：{weakness}。"
        f"情绪与语气指令（{emotion}）：{tone_guidance}"
        f"{memory_block}"
        "请用简洁、自然、有温度的中文回复，避免空泛说教，给出清晰可落地的下一步建议。"
    )
    messages = [{"role": "system", "content": system_prompt}]
    for item in history_items:
        role = item.get("role")
        text = item.get("content")
        if role in ("user", "assistant") and text:
            messages.append({"role": role, "content": text})
    messages.append({"role": "user", "content": content})
    return messages


def _build_mock_reply(avatar_id: str, emotion: str, content: str) -> str:
    preset = AVATAR_PRESETS.get(avatar_id, AVATAR_PRESETS[DEFAULT_AVATAR_ID])
    snippet = content[:18] + ("…" if len(content) > 18 else "")
    if emotion == "crushed":
        return f"先缓口气，不用逼自己马上做完。关于「{snippet}」，我们先休息两分钟，再只看最简单的一小步就行，我陪着你。"
    if emotion == "anxious":
        return f"别慌，遇到「{snippet}」很正常。我们可以先圈出卡住的关键词，再拆成两步慢慢核对，一步步来就稳了。"
    if emotion == "happy":
        return f"太棒了！「{snippet}」这波状态很稳，趁热打铁顺手记一句关键思路，下次复习会更轻松。"
    return f"收到，关于「{snippet}」，{preset['catchphrases'][0]}先理清已知条件，再对照目标一步一步推演。"


def stream_message_events(user_id: int, payload: dict, client_tz):
    """TWN-03 + TWN-05：生成 NDJSON 流式对话事件（delta* + done）。

    关键保证：
    1. 账号鉴权、画像读取与日额度校验在首帧前完成，异常直接走标准 HTTP 错误 JSON；
    2. 进入上游流式网络 I/O 前显式释放 DB 会话，避免慢流长期占用连接池；
    3. 流中途断流/上游报错不落库（无孤儿 user 消息），仅流完整生成后在同一事务内落库
       user_message + assistant_message 并更新 twin_profile.emotion，commit 后发单次 done；
    4. 按 12/10 三方协议，亲密度由前端对话成功后单独调用 POST /twin/intimacy 计分，本接口不重复累加。
    """
    portrait = account_service.get_portrait_snapshot(user_id)
    content = payload["content"]

    existing_profile = repository.get_twin_profile(user_id)
    avatar_id = existing_profile.avatar_id if existing_profile is not None else DEFAULT_AVATAR_ID
    if avatar_id not in AVATAR_PRESETS:
        avatar_id = DEFAULT_AVATAR_ID

    emotion, tone_guidance = detect_emotion(content)
    history_rows = repository.get_recent_twin_messages(user_id, limit=20)
    history_items = [{"role": row.role, "content": row.content} for row in history_rows]

    # TWN-04：仅在 personalized_rec 开启时召回相关长期记忆，并在释放 DB 连接前转成纯 dict
    personalized_enabled = _privacy_flag(portrait, "personalized_rec", default=True)
    recalled_memories: list[dict] = []
    if personalized_enabled:
        all_memories = repository.list_twin_memories(user_id, limit=memory_engine.MAX_MEMORIES_PER_USER)
        hits = memory_engine.rank_memories(content, all_memories, top_k=TWIN_MEMORY_CHAT_TOP_K)
        recalled_memories = [
            {"memory_type": mem.memory_type, "content": mem.content}
            for mem, _ in hits
        ]

    # 读完上下文与长期记忆后立刻释放数据库连接，绝不跨上游 LLM 流式等待持有事务/连接
    db.session.remove()

    llm_messages = _build_llm_messages(
        portrait,
        avatar_id,
        emotion,
        tone_guidance,
        history_items,
        content,
        recalled_memories=recalled_memories,
    )
    mock_reply = _build_mock_reply(avatar_id, emotion, content)

    # 立即触发单用户日额度校验（超限抛 429，在流开始前返回标准 HTTP 429）
    user_ts = utcnow_naive()
    chunk_iter = ai_client.stream_chat(
        llm_messages,
        user_id=user_id,
        client_tz=client_tz,
        mock_reply=mock_reply,
        max_tokens=TWIN_CHAT_MAX_TOKENS,
    )

    def _events():
        collected = []
        for delta in chunk_iter:
            if not delta:
                continue
            collected.append(delta)
            yield ndjson_delta(delta)

        full_reply = "".join(collected).strip()
        if not full_reply:
            raise ai_client.AIClientError()

        assistant_ts = utcnow_naive()
        try:
            profile = _get_or_create_profile(user_id, portrait)
            profile.emotion = emotion
            profile.mood_today = emotion
            profile.updated_at = assistant_ts
            user_msg, assistant_msg = repository.add_twin_message_pair(
                user_id,
                user_content=content,
                assistant_content=full_reply,
                emotion=emotion,
                user_created_at=user_ts,
                assistant_created_at=assistant_ts,
            )
            if personalized_enabled:
                for mem_type, mem_text in memory_engine.extract_memory_candidates(content, emotion=emotion):
                    repository.upsert_twin_memory(
                        user_id,
                        memory_type=mem_type,
                        content=mem_text,
                        content_hash=memory_engine.memory_content_hash(mem_text),
                        source_message_id=user_msg.id,
                        max_items=memory_engine.MAX_MEMORIES_PER_USER,
                        now=assistant_ts,
                    )
            db.session.commit()
            user_dict = user_msg.to_dict()
            assistant_dict = assistant_msg.to_dict()
        except Exception:
            db.session.rollback()
            raise

        yield ndjson_done(
            {
                "user_message": user_dict,
                "message": assistant_dict,
            }
        )

    return _events()


def _ensure_profile_row(user_id: int, portrait: dict):
    """仅确保 twin_profile 行存在（已存在时零写库、不改 updated_at，避免幂等请求空写行锁）。"""
    profile = repository.get_twin_profile(user_id)
    if profile is not None:
        return profile
    derived = _derive_persona_from_portrait(portrait, DEFAULT_AVATAR_ID)
    try:
        with db.session.begin_nested():
            return repository.create_twin_profile(
                user_id,
                avatar_id=DEFAULT_AVATAR_ID,
                personality=derived["personality"],
                catchphrases=derived["catchphrases"],
                weakness=derived["weakness"],
                emotion="calm",
                intimacy=0,
                mood_today="",
            )
    except IntegrityError:
        profile = repository.get_twin_profile(user_id, for_update=True)
        if profile is None:
            db.session.rollback()
            profile = repository.get_twin_profile(user_id)
        if profile is None:
            raise
        return profile


def add_intimacy(user_id: int, payload: dict, client_tz=None) -> dict:
    """TWN-07：亲密度事件上报（SQL 原子累加防并发丢失更新；daily_login 按客户端自然日幂等且重复调用零写库）。"""
    portrait = account_service.get_portrait_snapshot(user_id)
    event_type = payload["event_type"]
    points = INTIMACY_EVENT_POINTS[event_type]

    profile = _ensure_profile_row(user_id, portrait)
    now = utcnow_naive()
    if event_type == "daily_login":
        local_date, _, _ = _local_today_bounds(client_tz)
        claimed = repository.claim_daily_login_intimacy(user_id, local_date, points, now=now)
        effective_delta = points if claimed else 0
    else:
        repository.increment_intimacy(user_id, points, now=now)
        effective_delta = points
    db.session.commit()

    db.session.expire(profile)
    profile = repository.get_twin_profile(user_id)
    intimacy = int(profile.intimacy) if profile is not None else effective_delta
    level, level_title = compute_level(intimacy)
    return {
        "intimacy": intimacy,
        "level": level,
        "level_title": level_title,
        "delta": effective_delta,
    }


def search_memory(user_id: int, payload: dict) -> dict:
    """TWN-04：长期记忆检索（严格校验 personalized_rec 隐私开关；零命中返回空列表绝不编造）。"""
    portrait = account_service.get_portrait_snapshot(user_id)
    personalized_enabled = _privacy_flag(portrait, "personalized_rec", default=True)
    if not personalized_enabled:
        return {"items": [], "personalized_enabled": False}

    memories = repository.list_twin_memories(user_id, limit=memory_engine.MAX_MEMORIES_PER_USER)
    hits = memory_engine.rank_memories(payload["query"], memories, top_k=payload["top_k"])
    return {
        "items": [mem.to_dict(score=score) for mem, score in hits],
        "personalized_enabled": True,
    }


def list_memories(user_id: int, params: dict) -> dict:
    """TWN-04：分页查看本人长期记忆（支持按 memory_type 筛选；关闭 personalized_rec 时仍允许用户查看与清理旧记忆）。"""
    portrait = account_service.get_portrait_snapshot(user_id)
    personalized_enabled = _privacy_flag(portrait, "personalized_rec", default=True)
    items, total = repository.paginate_twin_memories(
        user_id,
        memory_type=params.get("memory_type"),
        page=params["page"],
        page_size=params["page_size"],
    )
    return {
        "items": [mem.to_dict() for mem in items],
        "total": total,
        "page": params["page"],
        "personalized_enabled": personalized_enabled,
    }


def delete_memory(user_id: int, memory_id: int) -> dict:
    """TWN-04：手动删除本人单条长期记忆（越权或不存在返回 404 NOT_FOUND，成功固定返回 {}）。"""
    account_service.ensure_active_user(user_id)
    if memory_id < 1 or memory_id > MAX_INT64:
        raise ApiError("NOT_FOUND", "记忆不存在或不属于当前用户", 404)
    deleted = repository.delete_twin_memory(user_id, memory_id)
    if not deleted:
        db.session.rollback()
        raise ApiError("NOT_FOUND", "记忆不存在或不属于当前用户", 404)
    db.session.commit()
    return {}


def _evaluate_proactive_candidate(
    portrait: dict,
    profile,
    latest_msg_at: datetime | None,
    now_utc: datetime,
) -> tuple[str, str, str] | None:
    """按当前情绪与对话间隔评估一条主动关怀候选 (scene, title, content)；无需打扰时返回 None。"""
    avatar_id = profile.avatar_id if profile is not None else DEFAULT_AVATAR_ID
    if avatar_id not in AVATAR_PRESETS:
        avatar_id = DEFAULT_AVATAR_ID
    preset = AVATAR_PRESETS[avatar_id]

    raw_emotion = (profile.emotion if profile is not None else "calm") or "calm"
    emotion = raw_emotion if raw_emotion in _EMOTION_META else "calm"

    user_info = (portrait or {}).get("user") or {}
    goal = _clean_prompt_field(user_info.get("goal"), "", max_len=40)

    # 低落情绪最高优先：仅温和共情安抚，严禁催促刷题/打卡
    if emotion == "crushed":
        return (
            "care_crushed",
            "先缓口气",
            "学习累了就先安心歇一会儿，今天完全不用逼自己赶进度，喝口温水放松一下，我一直陪着你。",
        )
    if emotion == "anxious":
        return (
            "encourage_anxious",
            "稳住节奏",
            "遇到卡壳是很正常的阶段，不用一下子啃完所有内容，先挑最顺手的一小步慢慢热身就好。",
        )
    if emotion == "happy":
        return (
            "celebrate_happy",
            "保持好手感",
            "最近这波状态很稳呀！趁手感正好，顺手花两分钟回顾一下刚拿下的关键思路，记得会更牢。",
        )

    if latest_msg_at is None:
        goal_hint = f"围绕「{goal}」" if goal else ""
        return (
            "welcome",
            f"{preset['label']}上线啦",
            f"你好呀，我是你的学伴「{preset['label']}」。{goal_hint}有卡壳的题或想聊聊计划，随时都可以来找我。",
        )

    if now_utc - latest_msg_at >= timedelta(hours=PROACTIVE_INACTIVE_HOURS):
        goal_hint = f"「{goal}」" if goal else "最近的复习"
        return (
            "check_in",
            "好久不见",
            f"这两天节奏怎么样？关于{goal_hint}如果想梳理下待办或聊聊卡点，随时来和我说一声～",
        )

    return None


def list_proactive(user_id: int, client_tz=None, *, now_utc: datetime | None = None) -> dict:
    """TWN-06：主动关怀消息列表（懒评估 + push_enabled 开关 + 本地 07:30-22:30 静默 + 日上限 2 条 + 同类 24h 冷却）。"""
    portrait = account_service.get_portrait_snapshot(user_id)
    push_enabled = _privacy_flag(portrait, "push_enabled", default=True)
    if not push_enabled:
        return {"items": [], "push_enabled": False, "suppressed_reason": "push_disabled"}

    if now_utc is None:
        utc_now = utcnow_naive()
    elif now_utc.tzinfo is not None:
        utc_now = now_utc.astimezone(timezone.utc).replace(tzinfo=None)
    else:
        utc_now = now_utc
    tz = client_tz or timezone.utc
    now_local = utc_now.replace(tzinfo=timezone.utc).astimezone(tz)
    local_date = now_local.date().isoformat()
    minutes_of_day = now_local.hour * 60 + now_local.minute

    if minutes_of_day < PROACTIVE_ACTIVE_START_MINUTE or minutes_of_day >= PROACTIVE_ACTIVE_END_MINUTE:
        items = repository.list_proactive_messages(user_id, limit=20)
        return {
            "items": [item.to_dict() for item in items],
            "push_enabled": True,
            "suppressed_reason": "quiet_hours",
        }

    profile = repository.get_twin_profile(user_id)
    latest_msg_at = repository.get_latest_message_time(user_id)
    if _evaluate_proactive_candidate(portrait, profile, latest_msg_at, utc_now) is None:
        items = repository.list_proactive_messages(user_id, limit=20)
        return {
            "items": [item.to_dict() for item in items],
            "push_enabled": True,
            "suppressed_reason": "no_trigger",
        }

    # 确保 twin_profile 存在并开启新事务加行锁串行化同用户并发拉取，在锁内重读最新状态防过期或双击重发
    _ensure_profile_row(user_id, portrait)
    db.session.commit()

    suppressed_reason = None
    window_start = utc_now - timedelta(hours=PROACTIVE_COOLDOWN_HOURS)
    try:
        locked_profile = repository.get_twin_profile(user_id, for_update=True)
        latest_msg_at = repository.get_latest_message_time(user_id)
        candidate = _evaluate_proactive_candidate(portrait, locked_profile, latest_msg_at, utc_now)
        if candidate is None:
            suppressed_reason = "no_trigger"
        else:
            scene, title, content = candidate
            day_cnt = repository.count_notifications_for_day(user_id, local_date)
            rolling_cnt = repository.count_notifications_since(user_id, window_start)
            if day_cnt >= PROACTIVE_DAILY_LIMIT or rolling_cnt >= PROACTIVE_DAILY_LIMIT:
                suppressed_reason = "daily_limit"
            elif repository.has_recent_notification_for_scene(user_id, scene, window_start):
                suppressed_reason = "cooldown"
            else:
                repository.create_notification_log(
                    user_id,
                    scene=scene,
                    title=title,
                    content=content,
                    local_date=local_date,
                    status="delivered",
                    now=utc_now,
                )
        items = repository.list_proactive_messages(user_id, limit=20)
        serialized = [item.to_dict() for item in items]
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    return {
        "items": serialized,
        "push_enabled": True,
        "suppressed_reason": suppressed_reason,
    }


def get_mood(user_id: int, client_tz=None) -> dict:
    """TWN-05：返回当前情绪、自然日今日情绪与对应语气策略（未建档/低置信度按 calm）。"""
    account_service.ensure_active_user(user_id)
    profile = repository.get_twin_mood(user_id)
    raw_emotion = (profile.emotion if profile is not None else "calm") or "calm"
    emotion = raw_emotion if raw_emotion in _EMOTION_META else "calm"

    _, start_utc, end_utc = _local_today_bounds(client_tz)
    today_emotion = repository.get_latest_user_message_emotion_between(user_id, start_utc, end_utc)
    mood_today = today_emotion if today_emotion in _EMOTION_META else ""

    meta = _EMOTION_META[emotion]
    return {
        "emotion": emotion,
        "label": meta["label"],
        "mood_today": mood_today,
        "tone": meta["tone"],
        "tone_guidance": _EMOTION_GUIDANCE[emotion],
        "reduce_push": meta["reduce_push"],
        "updated_at": iso_utc(profile.updated_at) if profile is not None else None,
    }


def export_user_data(user_id: int) -> dict:
    """供 account ACC-08 只读导出本人学伴数据（纯 dict，绝不触发建档或写库）。"""
    profile = repository.get_twin_profile(user_id)
    messages, next_before_id = repository.list_twin_messages(user_id, limit=500)
    memories = repository.list_twin_memories(user_id, limit=memory_engine.MAX_MEMORIES_PER_USER)
    notifications = repository.list_proactive_messages(user_id, limit=200)
    return {
        "profile": (
            {
                "avatar_id": profile.avatar_id,
                "emotion": profile.emotion,
                "intimacy": int(profile.intimacy or 0),
                "updated_at": iso_utc(profile.updated_at),
            }
            if profile is not None
            else None
        ),
        "messages": [m.to_dict() for m in messages],
        "memories": [m.to_dict() for m in memories],
        "notifications": [n.to_dict() for n in notifications],
        "truncated": next_before_id is not None or len(notifications) >= 200,
    }
