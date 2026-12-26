"""LOS-02 纯 Python 统一学情画像投影引擎（无副作用、确定性重放、缺失维度显式标 unknown）。"""

from collections import Counter
import math

from app.common.subjects import normalize_subject_tag

VALID_EMOTIONS = frozenset({"calm", "anxious", "crushed", "happy"})


def _safe_nonneg_int(value, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            return default
        v = int(value)
        return v if v >= 0 else default
    return default


def project_events(events) -> dict:
    """将按时间/ID 递增排列的本人事件流投影为 4 维统一学情画像快照（绝不写回任何业务表）。"""
    focus_sessions = 0
    focus_duration_sec = 0
    focus_interrupted = 0
    focus_by_subject: Counter[str] = Counter()

    wrong_added = 0
    wrong_mastered = 0
    wrong_by_subject: Counter[str] = Counter()

    emotion_counts: Counter[str] = Counter()
    latest_emotion = ""

    flashcards_reviewed = 0
    palace_reviews = 0
    quality_sum = 0
    quality_count = 0

    last_event_id = None

    for ev in events:
        if isinstance(ev, dict):
            ev_id = ev.get("id")
            ev_name = str(ev.get("event_name") or "").strip()
            payload = ev.get("payload")
        else:
            ev_id = getattr(ev, "id", None)
            ev_name = str(getattr(ev, "event_name", "") or "").strip()
            payload = getattr(ev, "payload", None)

        if isinstance(ev_id, int) and not isinstance(ev_id, bool):
            last_event_id = ev_id if last_event_id is None else max(last_event_id, ev_id)
        if not isinstance(payload, dict):
            payload = {}

        if ev_name == "timer.completed":
            focus_sessions += 1
            dur = _safe_nonneg_int(payload.get("duration_sec"), 0)
            focus_duration_sec += dur
            if payload.get("interrupted") is True:
                focus_interrupted += 1
            subj = normalize_subject_tag(payload.get("subject_tag"))
            focus_by_subject[subj] += dur

        elif ev_name == "solve.wrong_added":
            wrong_added += 1
            subj = normalize_subject_tag(payload.get("subject_tag"))
            wrong_by_subject[subj] += 1

        elif ev_name == "solve.wrong_mastered":
            wrong_mastered += 1

        elif ev_name == "twin.emotion_updated":
            raw_emo = payload.get("emotion")
            emo = raw_emo.strip().lower() if isinstance(raw_emo, str) else ""
            if emo in VALID_EMOTIONS:
                emotion_counts[emo] += 1
                latest_emotion = emo

        elif ev_name == "brain.flashcard_reviewed":
            flashcards_reviewed += 1
            q = payload.get("quality")
            if isinstance(q, int) and not isinstance(q, bool) and 0 <= q <= 5:
                quality_sum += q
                quality_count += 1

        elif ev_name == "palace.item_reviewed":
            palace_reviews += 1

    focus_summary = (
        {
            "status": "ready",
            "total_sessions": focus_sessions,
            "total_duration_sec": focus_duration_sec,
            "interrupted_sessions": focus_interrupted,
            "by_subject": dict(sorted(focus_by_subject.items())),
        }
        if focus_sessions > 0
        else {"status": "unknown"}
    )

    weakness_summary = (
        {
            "status": "ready",
            "wrong_added": wrong_added,
            "wrong_mastered": wrong_mastered,
            "top_subjects": [subj for subj, _ in wrong_by_subject.most_common(3)],
        }
        if (wrong_added > 0 or wrong_mastered > 0)
        else {"status": "unknown"}
    )

    emotion_summary = (
        {
            "status": "ready",
            "latest_emotion": latest_emotion,
            "counts": dict(sorted(emotion_counts.items())),
        }
        if emotion_counts
        else {"status": "unknown"}
    )

    review_summary = (
        {
            "status": "ready",
            "flashcards_reviewed": flashcards_reviewed,
            "palace_reviews": palace_reviews,
            "avg_quality": round(quality_sum / quality_count, 2) if quality_count > 0 else None,
        }
        if (flashcards_reviewed > 0 or palace_reviews > 0)
        else {"status": "unknown"}
    )

    return {
        "focus_summary": focus_summary,
        "weakness_summary": weakness_summary,
        "emotion_summary": emotion_summary,
        "review_summary": review_summary,
        "last_event_id": last_event_id,
    }
