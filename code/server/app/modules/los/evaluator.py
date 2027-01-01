"""LOS-03/04/07 纯 Python 决策规则引擎、冷却/静默/情绪护栏与 AI 建议润色解析器。

设计原则：
1. 纯函数、无数据库副作用，便于单元测试与并发锁内重评；
2. 情绪低落（crushed）与夜间静默（22:30–07:30 本地时间）严格抑制一切催学信号；
3. AI 润色仅作用于规则筛出的候选信号，任何上游异常、超额、格式错误或触发禁词均无感降级纯规则。
"""

from datetime import datetime, timedelta, timezone
import json
import re

MAX_DAILY_SIGNALS_PER_USER = 3
SIGNAL_TTL_HOURS = 24

# 客户端本地时间 07:30–22:30 为允许催学时段，其余时段为夜间静默
QUIET_END_MINUTE = 7 * 60 + 30      # 07:30
QUIET_START_MINUTE = 22 * 60 + 30   # 22:30

# 低落情绪安抚信号中严禁出现的催学/加压词汇（用于拦截 AI 润色越界）
CRUSHED_FORBIDDEN_WORDS: tuple[str, ...] = (
    "刷题",
    "打卡",
    "赶进度",
    "抓紧",
    "冲刺",
    "背诵",
    "加练",
    "别偷懒",
    "必须完成",
    "马上学",
    "快学",
    "做题",
    "背单词",
    "不能停",
)

_FENCED_JSON_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)


def _safe_int(value, default: int) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return int(value)
    return default


def _safe_float(value, default: float) -> float:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return float(value)
    return default


def local_day_bounds(now_utc: datetime, client_tz=None) -> tuple[str, datetime, datetime, bool]:
    """根据客户端时区返回 (local_date_str, day_start_utc_naive, day_end_utc_naive, is_quiet_hours)。"""
    tz = client_tz or timezone.utc
    utc_aware = now_utc.replace(tzinfo=timezone.utc) if now_utc.tzinfo is None else now_utc.astimezone(timezone.utc)
    now_local = utc_aware.astimezone(tz)
    local_date = now_local.date().isoformat()
    start_local = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    end_local = start_local + timedelta(days=1)
    start_utc = start_local.astimezone(timezone.utc).replace(tzinfo=None)
    end_utc = end_local.astimezone(timezone.utc).replace(tzinfo=None)
    minutes_of_day = now_local.hour * 60 + now_local.minute
    is_quiet = minutes_of_day < QUIET_END_MINUTE or minutes_of_day >= QUIET_START_MINUTE
    return local_date, start_utc, end_utc, is_quiet


def _dedup_append(reasons: list[str], reason: str) -> None:
    if reason and reason not in reasons:
        reasons.append(reason)


def _has_any_activity(profile_dict: dict) -> bool:
    for key in ("focus_summary", "weakness_summary", "emotion_summary", "review_summary"):
        block = profile_dict.get(key)
        if isinstance(block, dict) and block.get("status") == "ready":
            return True
    return False


def _match_single_rule(rule: dict, profile_dict: dict) -> dict | None:
    """按单条规则评估学情画像，命中返回信号负载 dict（不含 user_id/dedup_key），未命中返回 None。"""
    code = str(rule.get("code") or "")
    cfg = rule.get("condition_config") if isinstance(rule.get("condition_config"), dict) else {}

    focus = profile_dict.get("focus_summary") if isinstance(profile_dict.get("focus_summary"), dict) else {}
    weakness = profile_dict.get("weakness_summary") if isinstance(profile_dict.get("weakness_summary"), dict) else {}
    emotion = profile_dict.get("emotion_summary") if isinstance(profile_dict.get("emotion_summary"), dict) else {}
    review = profile_dict.get("review_summary") if isinstance(profile_dict.get("review_summary"), dict) else {}

    if code == "crushed_care":
        target_emo = str(cfg.get("emotion") or "crushed").strip().lower()
        if emotion.get("status") != "ready" or emotion.get("latest_emotion") != target_emo:
            return None
        return {
            "title": "先缓口气，照顾好状态",
            "content": "察觉到你最近压力有点大，今天先放慢节奏好好休息，不用勉强自己推进任务，随时可以来和学伴聊聊。",
            "action_payload": {"route": "/pages/twin/index", "action": "open_care"},
            "evidence": {
                "latest_emotion": emotion.get("latest_emotion"),
                "emotion_counts": dict(emotion.get("counts") or {}),
            },
        }

    if code == "focus_high_interrupt":
        if focus.get("status") != "ready":
            return None
        min_sessions = max(1, _safe_int(cfg.get("min_sessions"), 2))
        min_rate = max(0.0, min(1.0, _safe_float(cfg.get("min_interrupt_rate"), 0.5)))
        suggested_minutes = max(5, min(60, _safe_int(cfg.get("suggested_minutes"), 15)))
        total_sessions = _safe_int(focus.get("total_sessions"), 0)
        interrupted = _safe_int(focus.get("interrupted_sessions"), 0)
        if total_sessions < min_sessions:
            return None
        rate = interrupted / total_sessions
        if rate < min_rate:
            return None
        pct = int(round(rate * 100))
        return {
            "title": "建议切到短专注节奏",
            "content": f"近期 {total_sessions} 次专注中有 {interrupted} 次中断（中断率 {pct}%），建议下一轮先试 {suggested_minutes} 分钟短专注找回手感。",
            "action_payload": {
                "route": "/pages/timer/index",
                "mode": "countdown",
                "suggested_minutes": suggested_minutes,
            },
            "evidence": {
                "total_sessions": total_sessions,
                "interrupted_sessions": interrupted,
                "interrupt_rate": round(rate, 2),
            },
        }

    if code == "weakness_subject_drill":
        if weakness.get("status") != "ready":
            return None
        wrong_added = _safe_int(weakness.get("wrong_added"), 0)
        wrong_mastered = _safe_int(weakness.get("wrong_mastered"), 0)
        top_subjects = [s for s in (weakness.get("top_subjects") or []) if isinstance(s, str) and s.strip()]
        if wrong_added <= wrong_mastered or not top_subjects:
            return None
        top_subj = top_subjects[0]
        gap = wrong_added - wrong_mastered
        return {
            "title": f"优先巩固「{top_subj}」错题",
            "content": f"近期你在「{top_subj}」积累了 {gap} 道待掌握错题，建议去解题室重做原题或练 1–2 道变式题巩固思路。",
            "action_payload": {
                "route": "/pages/solve/index",
                "tab": "wrongs",
                "subject_tag": top_subj,
            },
            "evidence": {
                "wrong_added": wrong_added,
                "wrong_mastered": wrong_mastered,
                "top_subjects": top_subjects,
            },
        }

    if code == "flashcard_low_retention":
        if review.get("status") != "ready":
            return None
        min_reviewed = max(1, _safe_int(cfg.get("min_flashcards_reviewed"), 3))
        max_avg = _safe_float(cfg.get("max_avg_quality"), 3.0)
        reviewed = _safe_int(review.get("flashcards_reviewed"), 0)
        avg_quality = review.get("avg_quality")
        if reviewed < min_reviewed or avg_quality is None or isinstance(avg_quality, bool):
            return None
        avg_val = float(avg_quality)
        if avg_val >= max_avg:
            return None
        return {
            "title": "优先清空今日复习闪卡",
            "content": f"近期共复习 {reviewed} 次闪卡，平均掌握分 {avg_val:.2f}（低于 {max_avg:.1f}），建议先回智脑把到期闪卡再过一轮。",
            "action_payload": {
                "route": "/pages/brain/index",
                "tab": "flashcards",
                "due_only": True,
            },
            "evidence": {
                "flashcards_reviewed": reviewed,
                "avg_quality": round(avg_val, 2),
            },
        }

    if code == "palace_review_nudge":
        if not _has_any_activity(profile_dict):
            return None
        max_reviews = max(0, _safe_int(cfg.get("max_palace_reviews"), 0))
        palace_reviews = _safe_int(review.get("palace_reviews"), 0) if review.get("status") == "ready" else 0
        if palace_reviews > max_reviews:
            return None
        return {
            "title": "去记忆宫殿温习已存资料",
            "content": "你已经积累了不少学习记录，但最近还没进记忆宫殿复习，挑一件绑定的资料快速回顾一次，记忆留存会更稳。",
            "action_payload": {"route": "/pages/palace/index", "action": "review"},
            "evidence": {"palace_reviews": palace_reviews},
        }

    return None


def evaluate_rule_candidates(
    profile_dict: dict,
    rules: list[dict],
    *,
    local_date: str,
    target_modules: list[str] | None = None,
    is_quiet_hours: bool = False,
) -> tuple[list[dict], list[str]]:
    """按优先级运行规则匹配 + 情绪/夜间静默护栏，返回 (candidates, suppressed_reasons)。"""
    suppressed: list[str] = []
    candidates: list[dict] = []

    emotion = profile_dict.get("emotion_summary") if isinstance(profile_dict.get("emotion_summary"), dict) else {}
    is_crushed = emotion.get("status") == "ready" and emotion.get("latest_emotion") == "crushed"
    allowed_modules = set(target_modules) if target_modules else None

    sorted_rules = sorted(
        (r for r in rules if r.get("enabled", True)),
        key=lambda r: (-_safe_int(r.get("priority"), 50), str(r.get("code") or "")),
    )

    for rule in sorted_rules:
        code = str(rule.get("code") or "")
        target_module = str(rule.get("target_module") or "")
        signal_type = str(rule.get("signal_type") or "")
        if allowed_modules is not None and target_module not in allowed_modules:
            continue

        matched = _match_single_rule(rule, profile_dict)
        if matched is None:
            continue

        is_care = signal_type == "emotional_care" or code == "crushed_care"
        if not is_care:
            if is_crushed:
                _dedup_append(suppressed, "crushed_suppress")
                continue
            if is_quiet_hours:
                _dedup_append(suppressed, "quiet_hours")
                continue

        candidates.append(
            {
                "rule_code": code,
                "source": "rule",
                "target_module": target_module,
                "signal_type": signal_type,
                "title": matched["title"],
                "content": matched["content"],
                "action_payload": matched["action_payload"],
                "evidence": matched["evidence"],
                "priority": _safe_int(rule.get("priority"), 50),
                "cooldown_hours": max(0, _safe_int(rule.get("cooldown_hours"), 24)),
                "daily_limit": max(1, _safe_int(rule.get("daily_limit"), 1)),
                "local_date": local_date,
            }
        )

    return candidates, suppressed


def apply_frequency_guardrails(
    candidates: list[dict],
    recent_signals: list,
    *,
    now_utc: datetime,
    local_day_start_utc: datetime,
    local_day_end_utc: datetime,
    max_daily_total: int = MAX_DAILY_SIGNALS_PER_USER,
) -> tuple[list[dict], list[str]]:
    """执行单用户日总上限（本地自然日 + 滚动 24h 双校验防时区绕过）、单规则日上限与冷却期过滤。"""
    suppressed: list[str] = []
    allowed: list[dict] = []

    rolling_24h_cutoff = now_utc - timedelta(hours=24)
    existing_dedup_keys: set[str] = set()
    local_day_total = 0
    rolling_24h_total = 0
    rule_day_counts: dict[str, int] = {}
    rule_latest_created: dict[str, datetime] = {}

    for sig in recent_signals:
        created = getattr(sig, "created_at", None)
        rule_code = getattr(sig, "rule_code", "")
        dedup_key = getattr(sig, "dedup_key", "")
        if dedup_key:
            existing_dedup_keys.add(dedup_key)
        if created is None:
            continue
        if local_day_start_utc <= created < local_day_end_utc:
            local_day_total += 1
            rule_day_counts[rule_code] = rule_day_counts.get(rule_code, 0) + 1
        if created > rolling_24h_cutoff:
            rolling_24h_total += 1
        prev = rule_latest_created.get(rule_code)
        if prev is None or created > prev:
            rule_latest_created[rule_code] = created

    used_total = max(local_day_total, rolling_24h_total)
    remaining_budget = max(0, max_daily_total - used_total)

    for cand in candidates:
        code = cand["rule_code"]
        daily_limit = cand["daily_limit"]
        cooldown_hours = cand["cooldown_hours"]
        local_date = cand["local_date"]

        if remaining_budget <= 0:
            _dedup_append(suppressed, "daily_total_limit")
            continue

        day_count = rule_day_counts.get(code, 0)
        if day_count >= daily_limit:
            _dedup_append(suppressed, f"rule_daily_limit:{code}")
            continue

        latest = rule_latest_created.get(code)
        if cooldown_hours > 0 and latest is not None and latest > now_utc - timedelta(hours=cooldown_hours):
            _dedup_append(suppressed, f"rule_cooldown:{code}")
            continue

        if daily_limit == 1:
            dedup_key = f"{code}:{local_date}"
            if dedup_key in existing_dedup_keys:
                _dedup_append(suppressed, f"rule_daily_limit:{code}")
                continue
        else:
            seq = day_count + 1
            dedup_key = f"{code}:{local_date}:{seq}"
            while dedup_key in existing_dedup_keys:
                seq += 1
                dedup_key = f"{code}:{local_date}:{seq}"

        item = dict(cand)
        item["dedup_key"] = dedup_key[:64]
        allowed.append(item)
        existing_dedup_keys.add(item["dedup_key"])
        rule_day_counts[code] = day_count + 1
        rule_latest_created[code] = now_utc
        remaining_budget -= 1

    return allowed, suppressed


def build_ai_polish_messages(profile_dict: dict, candidates: list[dict]) -> list[dict]:
    """构造最小化、无 PII 的 AI 润色提示词（要求返回严格 JSON 数组）。"""
    safe_candidates = [
        {
            "rule_code": c["rule_code"],
            "target_module": c["target_module"],
            "signal_type": c["signal_type"],
            "title": c["title"],
            "content": c["content"],
            "evidence": c["evidence"],
        }
        for c in candidates
    ]
    safe_summary = {
        "focus_summary": profile_dict.get("focus_summary", {"status": "unknown"}),
        "weakness_summary": profile_dict.get("weakness_summary", {"status": "unknown"}),
        "emotion_summary": profile_dict.get("emotion_summary", {"status": "unknown"}),
        "review_summary": profile_dict.get("review_summary", {"status": "unknown"}),
    }
    system_prompt = (
        "你是备考学习助手 Karo 的决策文案润色器。你只负责将给定规则信号改写得更温和、具体、易执行。\n"
        "严格要求：\n"
        "1. 仅输出合法 JSON 数组，不要输出任何额外解释；\n"
        "2. 每个元素格式为 {\"rule_code\": \"...\", \"title\": \"...\", \"content\": \"...\"}；\n"
        "3. rule_code 必须原样保留输入值，title 不超过 30 字，content 不超过 140 字；\n"
        "4. 若 rule_code 为 crushed_care，只能温和安抚休息，严禁出现刷题、打卡、赶进度、抓紧、冲刺等催促词。"
    )
    user_prompt = json.dumps(
        {"profile": safe_summary, "candidates": safe_candidates},
        ensure_ascii=False,
    )
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]


def build_mock_ai_reply(candidates: list[dict]) -> str:
    """无 LLM_API_KEY 时用于开发/测试的可控确定性 JSON 润色输出。"""
    items = []
    for c in candidates:
        if c["rule_code"] == "crushed_care":
            title = "先停下来喘口气"
            content = "最近辛苦啦，今天先好好放松休息，不用有心理负担，随时可以来和学伴轻松聊聊。"
        else:
            title = f"{c['title']}"[:128]
            content = f"结合你的近期学情：{c['content']}"[:500]
        items.append({"rule_code": c["rule_code"], "title": title, "content": content})
    return json.dumps(items, ensure_ascii=False)


def _extract_json_array(raw_text: str):
    """正则优先提取 Markdown 围栏内 JSON 数组，失败后退回首尾 [...] 截取解析。"""
    if not isinstance(raw_text, str) or not raw_text.strip():
        return None
    text = raw_text.strip()
    for match in _FENCED_JSON_RE.finditer(text):
        snippet = match.group(1).strip()
        try:
            parsed = json.loads(snippet)
            if isinstance(parsed, list):
                return parsed
        except json.JSONDecodeError:
            continue
    try:
        parsed = json.loads(text)
        if isinstance(parsed, list):
            return parsed
    except json.JSONDecodeError:
        pass
    start = text.find("[")
    end = text.rfind("]")
    if start != -1 and end > start:
        try:
            parsed = json.loads(text[start : end + 1])
            if isinstance(parsed, list):
                return parsed
        except json.JSONDecodeError:
            return None
    return None


def parse_ai_polish_response(raw_text: str, candidates: list[dict]) -> dict[str, tuple[str, str]]:
    """严格解析并安全校验 AI 润色结果，返回 {rule_code: (title, content)}；非法/触发禁词项自动丢弃。"""
    parsed = _extract_json_array(raw_text)
    if not isinstance(parsed, list):
        return {}

    valid_codes = {c["rule_code"] for c in candidates}
    polished: dict[str, tuple[str, str]] = {}

    for item in parsed:
        if not isinstance(item, dict):
            continue
        code = item.get("rule_code")
        title = item.get("title")
        content = item.get("content")
        if not isinstance(code, str) or code.strip() not in valid_codes:
            continue
        if not isinstance(title, str) or not isinstance(content, str):
            continue
        clean_title = " ".join(title.strip().split())
        clean_content = " ".join(content.strip().split())
        if not clean_title or not clean_content or len(clean_title) > 128 or len(clean_content) > 500:
            continue
        code_key = code.strip()
        if code_key == "crushed_care":
            combined = clean_title + clean_content
            if any(word in combined for word in CRUSHED_FORBIDDEN_WORDS):
                continue
        polished[code_key] = (clean_title, clean_content)

    return polished
