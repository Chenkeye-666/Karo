"""solve 服务层：OCR 识题（SLV-01）、提交求解与详情读（SLV-03）、错题本（SLV-04/05）、
解题历史（SLV-06）、引导式求解（SLV-07）、变式题推荐（SLV-08）与跨模块只读导出钩子（ACC-08）均已实现。
"""

import hashlib
import json
import logging
import re
from pathlib import Path

from sqlalchemy.exc import IntegrityError

from app.common import ai_client, storage
from app.common.errors import ApiError
from app.common.response import iso_utc
from app.common.streaming import ndjson_delta, ndjson_done
from app.common.subjects import DEFAULT_SUBJECT_TAG, normalize_subject_filter, normalize_subject_tag
from app.extensions import db
from app.modules.account import service as account_service
from app.modules.solve import repository
from app.modules.solve import settings as solve_settings
from app.modules.solve.models import (
    REVIEW_STATUS_MASTERED,
    REVIEW_STATUS_NEW,
    REVIEW_STATUS_REVIEWED,
    SOURCE_MANUAL,
    STATUS_HINTING,
    STATUS_SOLVED,
    _utcnow,
)

logger = logging.getLogger(__name__)

MAX_INT64 = (1 << 63) - 1

SOLVE_STEP_MARK = "【解题步骤】"
SOLVE_ANSWER_MARK = "【最终答案】"
SOLVE_TAGS_MARK = "【知识点】"
SOLVE_REVIEW_MARK = "【是否需核对】"
SOLVE_MAX_STEPS = 20
SOLVE_MAX_TAGS = 5
SUBJECT_UNCATEGORIZED = DEFAULT_SUBJECT_TAG
UNCERTAIN_WORDS = ("不确定", "无法确认", "信息不足")
OCR_ALLOWED_EXTS = (".png", ".jpg", ".jpeg")
OCR_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
OCR_JPEG_MAGIC = b"\xff\xd8\xff"
SOLVE_SYSTEM_PROMPT = (
    "你是一名全科备考辅导老师。请用中文讲解，严格按以下四段固定格式输出，"
    "四段标题必须逐字保留，不要输出 JSON、不要加代码块：\n"
    "【解题步骤】\n"
    "每行一步，行首用 1. 2. 3. 编号，只写思路与推导。\n"
    "【最终答案】\n"
    "只写最终结果一行。\n"
    "【知识点】\n"
    "用顿号分隔的 1-5 个知识点标签。\n"
    "【是否需核对】\n"
    "只写“是”或“否”；信息不足、题目有歧义或你不确定时必须写“是”。"
)
SOLVE_MOCK_REPLY = (
    "【解题步骤】\n"
    "1. 读取题干中的已知条件与待求量。\n"
    "2. 选择对应公式或定理解开中间量。\n"
    "3. 代入计算并检查单位与量级。\n\n"
    "【最终答案】\n"
    "【占位答案】当前为本地降级模式，未接入真实模型，请核对题干后重试。\n\n"
    "【知识点】\n"
    "题干理解、公式代入\n\n"
    "【是否需核对】\n"
    "是\n"
)
SOLVE_OCR_PROMPT = (
    "请识别图片中的题目，仅输出题干文字；数学公式用简洁 LaTeX 表示（如 $x^2$、\\frac{a}{b}）。"
    "不要输出解题步骤、答案或任何多余说明。"
)
OCR_PLACEHOLDER = "【拍照识题占位】请核对或补充题干后点击求解"
SOLVE_HINTS_SYSTEM_PROMPT = (
    "你是一名解题引导老师。只输出一个严格 JSON 数组，恰好包含 3 条中文提示，"
    "依次为「审题破冰（≤40 字）」「公式搭桥（≤60 字）」「关键点拨」；"
    "前两层不得出现最终答案或结果数值；不要输出 JSON 以外的任何解释、代码块或 Markdown。"
)
SOLVE_HINTS_MOCK = [
    "请先读题，圈出已知条件与所求",
    "本题用对应公式连接已知与所求",
    "梳理关键步骤，先不代入最终结果",
]
SOLVE_VARIANTS_SYSTEM_PROMPT = (
    "你是一名全科出题老师。基于错题题干与知识点，按 difficulty（same 同难度 / easier 降阶 / harder 抬阶）"
    "出 count 道同类变式题。只输出一个严格 JSON 数组，每项含 question_text / answer / solution_steps（字符串数组）"
    "/ knowledge_tags（字符串数组）/ difficulty；不要输出 JSON 以外的任何解释、代码块或 Markdown。"
)
SOLVE_VARIANTS_MOCK = [
    {
        "question_text": "请先尝试独立求解原题，梳理已知条件与所求。",
        "answer": "（占位）当前为本地降级模式，未接入真实模型。",
        "solution_steps": ["先明确已知量与待求量", "再选择对应公式或定理"],
        "knowledge_tags": ["题干理解"],
        "difficulty": "same",
    }
]


def normalize_question(text: str) -> str:
    """定向全半角归一化：全角空格转半角、全角 ASCII 区间减 0xFEE0，其余原样。

    空白归一为单个空格后，删除「两侧至少一侧非字母数字」的空格（压掉符号/中文与字母数字
    之间的空格），但保留「两侧都是字母数字」的空格（区分 1 2/3 vs 12/3、every day vs everyday）。
    刻意不用 NFKC（避免 x² 与 x₂ 被兼容分解成 x2 而误判重复），也不做 lower。
    """
    result = []
    for ch in text:
        if ch == "　":
            result.append(" ")
        elif "！" <= ch <= "～":
            result.append(chr(ord(ch) - 0xFEE0))
        else:
            result.append(ch)
    s = "".join(result)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"(?<![A-Za-z0-9]) | (?![A-Za-z0-9])", "", s)
    return s


def question_hash(text: str) -> str:
    """题干去重指纹：恒 64 位小写 hex，绝不空串。"""
    return hashlib.sha256(normalize_question(text).encode("utf-8")).hexdigest()


_MARKS = (SOLVE_STEP_MARK, SOLVE_ANSWER_MARK, SOLVE_TAGS_MARK, SOLVE_REVIEW_MARK)
_STEP_PREFIX_RE = re.compile(r"^\s*(?:\d{1,2}\s*[.、)．]|[(（]\s*\d{1,2}\s*[)）])\s*")


def _extract_section(text: str, mark: str):
    """提取 mark 标题到下一标题之间的内容；返回 (body, anchored)。

    anchored=True 表示 mark 与结束边界都是行首匹配；False 表示头部或结束边界
    走了非行首的 text.find 回退（正文顺口复述标题，可能误切），调用方据此强制
    needs_review。
    无该 mark 时返回 (None, True)。
    """
    m = re.search(r"(?m)^\s*" + re.escape(mark), text)
    if m:
        start = m.end()
        anchored = True
    else:
        pos = text.find(mark)
        if pos < 0:
            return None, True
        start = pos + len(mark)
        anchored = False
    end = len(text)
    for other in _MARKS:
        if other == mark:
            continue
        rel = re.search(r"(?m)^\s*" + re.escape(other), text[start:])
        if rel:
            p = start + rel.start()
        else:
            p = text.find(other, start)
            if p >= 0:
                anchored = False
        if 0 <= p < end:
            end = p
    return text[start:end].strip(), anchored


def _fallback_steps(full: str) -> list[str]:
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", full) if p.strip()]
    if not paragraphs:
        return [full] if full else ["（模型未返回可解析的解题内容）"]
    if len(paragraphs) > SOLVE_MAX_STEPS:
        head = paragraphs[: SOLVE_MAX_STEPS - 1]
        tail = "\n".join(paragraphs[SOLVE_MAX_STEPS - 1 :])
        return head + [tail]
    return paragraphs


def _split_steps(body: str) -> list[str]:
    lines = [p.strip() for p in re.split(r"\n+", body) if p.strip()]
    cleaned = [_STEP_PREFIX_RE.sub("", p).strip() for p in lines]
    steps = [s for s in cleaned if s]
    return steps[:SOLVE_MAX_STEPS]


def _parse_review_flag(section: str) -> bool:
    body = section.strip()
    has_yes = "是" in body
    has_no = "否" in body
    if has_yes and not has_no:
        return True
    if has_no and not has_yes:
        return False
    return True


def _parse_solution(text: str, subject_tag: str) -> dict:
    """四段中文模板解析 + 强兜底：任何字段类型都不许漂移。"""
    full = (text or "").strip()
    fallback_used = False
    unanchored = False

    steps_section, anchored = _extract_section(full, SOLVE_STEP_MARK)
    if not anchored:
        unanchored = True
    steps = _split_steps(steps_section) if steps_section else []
    if not steps:
        steps = _fallback_steps(full)
        fallback_used = True

    answer_section, anchored = _extract_section(full, SOLVE_ANSWER_MARK)
    if not anchored:
        unanchored = True
    final_answer = answer_section or ""
    if not final_answer:
        if steps_section is not None:
            # 有步骤但无答案：禁止「最后一段」兜底（会含【解题步骤】原文）
            final_answer = "（解答生成未完整，请核对步骤或重新求解）"
            fallback_used = True
        else:
            paragraphs = [p.strip() for p in re.split(r"\n\s*\n", full) if p.strip()]
            final_answer = paragraphs[-1] if paragraphs else full
            fallback_used = True

    tags_section, anchored = _extract_section(full, SOLVE_TAGS_MARK)
    if not anchored:
        unanchored = True
    tags = []
    if tags_section:
        for part in re.split(r"[、,，;；\s]+", tags_section):
            p = part.strip()
            if p and p != SUBJECT_UNCATEGORIZED and p not in tags:
                tags.append(p)
    if not tags:
        fallback_tag = subject_tag if subject_tag and subject_tag != SUBJECT_UNCATEGORIZED else ""
        if fallback_tag:
            tags = [fallback_tag]
        fallback_used = True
    tags = tags[:SOLVE_MAX_TAGS]

    review_section, anchored = _extract_section(full, SOLVE_REVIEW_MARK)
    if not anchored:
        unanchored = True
    if review_section is None:
        needs_review = True
        fallback_used = True
    else:
        needs_review = _parse_review_flag(review_section)
        # 关键词只在段内兜底，不看全文
        if any(word in review_section for word in UNCERTAIN_WORDS):
            needs_review = True
    if fallback_used or unanchored:
        needs_review = True

    return {
        "solution_steps": steps,
        "final_answer": final_answer.strip(),
        "knowledge_tags": tags,
        "needs_review": bool(needs_review),
    }


def _build_solve_messages(question_text: str, subject_tag: str) -> list[dict]:
    hint = f"科目：{subject_tag}\n" if subject_tag and subject_tag != SUBJECT_UNCATEGORIZED else ""
    return [
        {"role": "system", "content": SOLVE_SYSTEM_PROMPT},
        {"role": "user", "content": f"{hint}题目：{question_text}"},
    ]


def _build_hints_messages(question_text: str, subject_tag: str, stuck_point) -> list[dict]:
    """组装 hints 的 messages：科目（未分类省略）+ 题目 + 可选卡点。"""
    parts = []
    if subject_tag and subject_tag != SUBJECT_UNCATEGORIZED:
        parts.append(f"科目：{subject_tag}")
    parts.append(f"题目：{question_text}")
    if stuck_point:
        parts.append(f"卡点：{stuck_point}")
    return [
        {"role": "system", "content": SOLVE_HINTS_SYSTEM_PROMPT},
        {"role": "user", "content": "\n".join(parts)},
    ]


def _try_parse_hints_json(raw: str):
    """尝试 json.loads 并按 list / 长度 3 / 全非空字符串强校验；任一不满足返回 None。"""
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(parsed, list) or len(parsed) != 3:
        return None
    if not all(isinstance(x, str) and x.strip() for x in parsed):
        return None
    return [x.strip() for x in parsed]


def _parse_hints(text: str) -> list[str]:
    """解析模型返回的严格 JSON 数组：兼容 Markdown 围栏与围栏外多余文字（先剥围栏、再按首尾 [] 截取兜底）；
    必须为 list、长度 3、元素均为非空字符串，否则抛 AIClientError（502）。"""
    raw = (text or "").strip()

    # 剥离外层 Markdown 围栏（首行 ``` 可带 json/JSON 语言标记，去掉首行与末尾闭合 ```）
    if raw.startswith("```"):
        lines = raw.splitlines()
        if len(lines) >= 2:
            lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
        raw = "\n".join(lines).strip()

    parsed = _try_parse_hints_json(raw)
    if parsed is not None:
        return parsed

    # 截取首个 [ 到最后一个 ] 之间（含两端括号）再解析
    start = raw.find("[")
    end = raw.rfind("]")
    if start != -1 and end != -1 and end >= start:
        parsed = _try_parse_hints_json(raw[start : end + 1])
        if parsed is not None:
            return parsed

    raise ai_client.AIClientError()


def _build_variants_messages(question_text, subject_tag, knowledge_tags, difficulty, count):
    """组装 variants 的 messages：科目 + 错题题干 + 知识点 + 难度 + 数量。"""
    parts = []
    if subject_tag and subject_tag != SUBJECT_UNCATEGORIZED:
        parts.append(f"科目：{subject_tag}")
    parts.append(f"错题题干：{question_text}")
    if knowledge_tags:
        parts.append(f"知识点：{'、'.join(knowledge_tags)}")
    parts.append(f"难度：{difficulty}")
    parts.append(f"数量：{count}")
    return [
        {"role": "system", "content": SOLVE_VARIANTS_SYSTEM_PROMPT},
        {"role": "user", "content": "\n".join(parts)},
    ]


def _clean_string_list(value):
    """逐项 strip 并过滤空串、剔非字符串；不去重。"""
    if not isinstance(value, list):
        return []
    cleaned = []
    for x in value:
        if isinstance(x, str):
            s = x.strip()
            if s:
                cleaned.append(s)
    return cleaned


def _try_parse_variants_json(raw):
    """尝试 json.loads 并按变式题对象强校验清洗；返回清洗后的 list（可能为空）。"""
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return []
    if not isinstance(parsed, list):
        return []
    cleaned = []
    for item in parsed:
        if not isinstance(item, dict):
            continue
        question_text = item.get("question_text")
        answer = item.get("answer")
        if not isinstance(question_text, str) or not question_text.strip():
            continue
        if not isinstance(answer, str) or not answer.strip():
            continue
        solution_steps = _clean_string_list(item.get("solution_steps"))
        knowledge_tags = _clean_string_list(item.get("knowledge_tags"))
        cleaned.append({
            "question_text": question_text.strip(),
            "answer": answer.strip(),
            "solution_steps": solution_steps,
            "knowledge_tags": knowledge_tags,
            "difficulty": item.get("difficulty"),
        })
    return cleaned


def _parse_variants(text):
    """解析变式题 JSON 数组：先正则提取成对围栏块，再按首尾 [] 截取兜底；空/非法 → AIClientError（502）。"""
    raw = (text or "").strip()

    # 1. 正则提取全文内成对 ``` 围栏块（语言标记兼容 json/JSON/空）
    fence = re.search(r"```(?:json|JSON)?[ \t]*\n?(.*?)\n?```", raw, re.S)
    if fence:
        parsed = _try_parse_variants_json(fence.group(1).strip())
        if parsed:
            return parsed

    # 2. 首尾 [] 截取兜底
    start = raw.find("[")
    end = raw.rfind("]")
    if start != -1 and end != -1 and end >= start:
        parsed = _try_parse_variants_json(raw[start : end + 1])
        if parsed:
            return parsed

    raise ai_client.AIClientError()


def _format_size_limit(max_bytes: int) -> str:
    if max_bytes >= 1024 * 1024 and max_bytes % (1024 * 1024) == 0:
        return f"{max_bytes // (1024 * 1024)}MB"
    if max_bytes >= 1024 * 1024:
        return f"{max_bytes / (1024 * 1024):.1f}MB"
    return f"{max_bytes} 字节"


def _dump_session(rec) -> dict:
    """详情读 10 键：数组过滤非字符串元素，字符串兜底 or ""。"""
    return {
        "id": rec.id,
        "subject_tag": rec.subject_tag or "",
        "source": rec.source or "",
        "question_text": rec.question_text or "",
        "image_url": rec.image_url or "",
        "solution_steps": [x for x in (rec.solution_steps or []) if isinstance(x, str)],
        "final_answer": rec.final_answer or "",
        "knowledge_tags": [x for x in (rec.knowledge_tags or []) if isinstance(x, str)],
        "needs_review": bool(rec.needs_review),
        "created_at": iso_utc(rec.created_at),
    }


def _dump_session_summary(rec) -> dict:
    """历史列表精简摘要 7 键：不含 solution_steps / final_answer / knowledge_tags。"""
    return {
        "id": rec.id,
        "subject_tag": rec.subject_tag or "",
        "source": rec.source or "",
        "question_text": rec.question_text or "",
        "image_url": rec.image_url or "",
        "needs_review": bool(rec.needs_review),
        "created_at": iso_utc(rec.created_at),
    }


def _dump_wrong(rec) -> dict:
    """错题 10 键：session_id/reviewed_at 可 None，数组过滤，其余字符串同 _dump_session 一律 or ""。"""
    return {
        "id": rec.id,
        "session_id": rec.session_id,
        "question_text": rec.question_text or "",
        "subject_tag": rec.subject_tag or "",
        "answer": rec.answer or "",
        "knowledge_tags": [x for x in (rec.knowledge_tags or []) if isinstance(x, str)],
        "wrong_reason": rec.wrong_reason or "",
        "review_status": rec.review_status,
        "reviewed_at": iso_utc(rec.reviewed_at),
        "created_at": iso_utc(rec.created_at),
    }


def ocr(user_id, file_storage, payload):
    """SLV-01：拍照识题。校验顺序严格照 brain，随后按 (user_id, image_hash) 命中缓存去重：
    mock provider 维持占位（不落库、不扣额度）；real provider 调 ai_client.vision_extract 真识图
    并落 solve_ocr_record 缓存。缓存命中路径严禁调 vision_extract（不重复扣 ocr 额度）。"""
    account_service.ensure_active_user(user_id)

    if file_storage is None or not getattr(file_storage, "filename", ""):
        raise ApiError("VALIDATION_ERROR", "请上传有效的 file 文件", 422)

    filename = file_storage.filename
    ext = Path(filename or "").suffix.lower()
    if ext not in OCR_ALLOWED_EXTS:
        raise ApiError("VALIDATION_ERROR", "仅支持 png、jpg、jpeg 格式", 422)

    max_bytes = solve_settings.solve_max_image_bytes()
    raw_bytes = file_storage.read(max_bytes + 1)
    if not raw_bytes:
        raise ApiError("VALIDATION_ERROR", "上传文件内容不能为空", 422)
    if len(raw_bytes) > max_bytes:
        raise ApiError("FILE_TOO_LARGE", f"文件大小不能超过 {_format_size_limit(max_bytes)}", 413)

    if ext == ".png" and not raw_bytes.startswith(OCR_PNG_MAGIC):
        raise ApiError("VALIDATION_ERROR", "无效的 PNG 图片文件头", 422)
    if ext in (".jpg", ".jpeg") and not raw_bytes.startswith(OCR_JPEG_MAGIC):
        raise ApiError("VALIDATION_ERROR", "无效的 JPEG 图片文件头", 422)

    image_hash = hashlib.sha256(raw_bytes).hexdigest()

    cached = repository.get_ocr_record(user_id, image_hash)
    if cached is not None:
        return {
            "question_text": cached.question_text or "",
            "image_url": cached.image_url or "",
            "uncertain_segments": [x for x in (cached.uncertain_segments or []) if isinstance(x, str)],
        }

    if solve_settings.ocr_provider() == "mock":
        image_url = storage.save_bytes(user_id, filename, raw_bytes, namespace="solve")
        subject_tag = normalize_subject_tag(payload.get("subject_tag"))
        label = f"【拍照识题占位 · {subject_tag}】" if subject_tag != SUBJECT_UNCATEGORIZED else "【拍照识题占位】"
        return {
            "question_text": f"{label}请核对或补充题干后点击求解",
            "image_url": image_url,
            "uncertain_segments": ["当前为占位识别，请手动补充或修改题干"],
        }

    image_url = storage.save_bytes(user_id, filename, raw_bytes, namespace="solve")
    mime_type = "image/png" if ext == ".png" else "image/jpeg"
    db.session.remove()

    try:
        extracted = ai_client.vision_extract(
            raw_bytes,
            mime_type=mime_type,
            prompt=SOLVE_OCR_PROMPT,
            user_id=user_id,
            mock_reply=OCR_PLACEHOLDER,
        )
    except ApiError as exc:
        if exc.code == "AI_QUOTA_EXCEEDED":
            return {
                "question_text": f"{OCR_PLACEHOLDER}（今日识图额度已用完，已保留原图归档）",
                "image_url": image_url,
                "uncertain_segments": [],
            }
        if exc.code == "FILE_TOO_LARGE":
            return {
                "question_text": f"{OCR_PLACEHOLDER}（图片超过识图体积上限，已保留原图归档）",
                "image_url": image_url,
                "uncertain_segments": [],
            }
        # 其它 ApiError（如 502）：清理已落盘的孤儿图，保留原错误码原样上抛
        storage.delete_stored_file(image_url)
        raise
    except Exception:
        # 非 ApiError 异常（网络/解码等）：同样清理孤儿图后原样上抛，不转成 500
        storage.delete_stored_file(image_url)
        raise

    question_text = (extracted or "").strip()
    # 占位 / 空文本绝不写缓存，直接返回占位回包
    if not question_text or question_text == OCR_PLACEHOLDER:
        return {
            "question_text": OCR_PLACEHOLDER,
            "image_url": image_url,
            "uncertain_segments": [],
        }

    try:
        repository.create_ocr_record(user_id, {
            "image_hash": image_hash,
            "image_url": image_url,
            "question_text": question_text,
            "uncertain_segments": [],
        })
        db.session.commit()
    except IntegrityError:
        # 并发同图撞唯一键：回退到缓存命中结果
        db.session.rollback()
        cached = repository.get_ocr_record(user_id, image_hash)
        if cached is not None:
            # 并发方先落库胜出：删除本请求刚落盘的文件，按缓存命中返回
            storage.delete_stored_file(image_url)
            return {
                "question_text": cached.question_text or "",
                "image_url": cached.image_url or "",
                "uncertain_segments": [x for x in (cached.uncertain_segments or []) if isinstance(x, str)],
            }
        raise
    except Exception:
        db.session.rollback()
        raise
    return {
        "question_text": question_text,
        "image_url": image_url,
        "uncertain_segments": [],
    }


def create_session(user_id, payload, client_tz=None):
    """SLV-03：提交求解（流式）。账号/额度校验与 db.session.remove() 都在首帧前完成；
    流结束后才解析并单事务落库，断流不落库；commit 成功后发且仅发一次 done。"""
    account_service.ensure_active_user(user_id)
    question_text = payload["question_text"]
    subject_tag = normalize_subject_tag(payload.get("subject_tag"))
    source = payload["source"]
    image_url = payload.get("image_url") or ""
    if image_url and not re.fullmatch(rf"/uploads/solve/{user_id}/[A-Za-z0-9_-]{{1,64}}\.(?:png|jpg|jpeg)", image_url):
        raise ApiError("VALIDATION_ERROR", "非法的题目图片路径", 422)
    messages = _build_solve_messages(question_text, subject_tag)
    chosen_model = solve_settings.solve_llm_model()

    db.session.remove()

    chunk_iter = ai_client.stream_chat(
        messages,
        user_id=user_id,
        client_tz=client_tz,
        mock_reply=SOLVE_MOCK_REPLY,
        model=chosen_model,
        max_tokens=solve_settings.solve_llm_max_tokens(),
        timeout=solve_settings.solve_llm_timeout_seconds(),
    )

    def _events():
        collected = []
        for delta in chunk_iter:
            if not delta:
                continue
            collected.append(delta)
            yield ndjson_delta(delta)

        full_text = "".join(collected).strip()
        if not full_text:
            raise ai_client.AIClientError()

        parsed = _parse_solution(full_text, subject_tag)
        try:
            rec = repository.create_solve_session(user_id, {
                "subject_tag": subject_tag,
                "source": source,
                "question_text": question_text,
                "image_url": image_url,
                "solution_steps": parsed["solution_steps"],
                "final_answer": parsed["final_answer"],
                "knowledge_tags": parsed["knowledge_tags"],
                "needs_review": parsed["needs_review"],
                "model": chosen_model,
                "status": STATUS_SOLVED,
            })
            db.session.commit()
            session_id = rec.id
        except Exception:
            db.session.rollback()
            raise

        yield ndjson_done({"session_id": session_id})

    return _events()


def get_session(user_id, session_id):
    """SLV-03：解题结果详情读。"""
    account_service.ensure_active_user(user_id)
    if not isinstance(session_id, int) or session_id < 1 or session_id > MAX_INT64:
        raise ApiError("NOT_FOUND", "解题记录不存在", 404)
    rec = repository.get_solve_session(user_id, session_id)
    if rec is None or rec.status != STATUS_SOLVED:
        raise ApiError("NOT_FOUND", "解题记录不存在", 404)
    return _dump_session(rec)


def create_wrong(user_id, payload):
    """SLV-04：一键收入错题本（(user_id, question_hash) 去重，重复 409）。"""
    account_service.ensure_active_user(user_id)
    rec = repository.get_solve_session(user_id, payload["session_id"])
    if rec is None or rec.status != STATUS_SOLVED:
        raise ApiError("NOT_FOUND", "解题记录不存在", 404)
    h = question_hash(rec.question_text)
    if repository.get_wrong_by_hash(user_id, h) is not None:
        raise ApiError("WRONG_DUPLICATE", "该题已在错题本中", 409)
    try:
        w = repository.create_wrong_question(user_id, {
            "session_id": rec.id,
            "question_text": rec.question_text,
            "question_hash": h,
            "subject_tag": normalize_subject_tag(rec.subject_tag),
            "answer": rec.final_answer or "",
            "knowledge_tags": [x for x in (rec.knowledge_tags or []) if isinstance(x, str)],
            "wrong_reason": (payload.get("wrong_reason") or "").strip(),
            "review_status": REVIEW_STATUS_NEW,
        })
        from app.modules.los import service as los_service
        try:
            los_service.record_event(
                user_id,
                event_name="solve.wrong_added",
                event_id=str(w.id),
                source_module="solve",
                payload={"subject_tag": w.subject_tag},
                occurred_at=w.created_at,
            )
        except Exception:
            logger.warning("los auto-instrument failed: %s", "solve.wrong_added", exc_info=True)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise ApiError("WRONG_DUPLICATE", "该题已在错题本中", 409)
    return {"wrong": _dump_wrong(w)}


def list_wrongs(user_id, params):
    """SLV-05：错题筛选分页（subject_tag/review_status 空串不筛；「高数」兼容映射「数学」）。"""
    account_service.ensure_active_user(user_id)
    subject_tag = normalize_subject_filter(params.get("subject_tag")) or ""
    review_status = (params.get("review_status") or "").strip()
    rows, total = repository.list_wrong_questions(user_id, {
        "subject_tag": subject_tag,
        "review_status": review_status,
        "page": params["page"],
        "page_size": params["page_size"],
    })
    return {"items": [_dump_wrong(x) for x in rows], "total": total, "page": params["page"]}


def update_wrong(user_id, wrong_id, payload):
    """SLV-05：补错因 / 标记掌握（reviewed_at 联动）。"""
    account_service.ensure_active_user(user_id)
    if not payload:
        raise ApiError("VALIDATION_ERROR", "至少传入一项待更新字段", 422)
    if not isinstance(wrong_id, int) or wrong_id < 1 or wrong_id > MAX_INT64:
        raise ApiError("NOT_FOUND", "错题不存在", 404)
    rec = repository.get_wrong_question(user_id, wrong_id)
    if rec is None:
        raise ApiError("NOT_FOUND", "错题不存在", 404)

    fields = {}
    if "wrong_reason" in payload:
        fields["wrong_reason"] = (payload["wrong_reason"] or "").strip()
    if "review_status" in payload:
        new_status = payload["review_status"]
        fields["review_status"] = new_status
        if new_status in (REVIEW_STATUS_REVIEWED, REVIEW_STATUS_MASTERED):
            if rec.reviewed_at is None:
                fields["reviewed_at"] = _utcnow()
        elif new_status == REVIEW_STATUS_NEW:
            fields["reviewed_at"] = None
    should_emit_mastered = (
        payload.get("review_status") == REVIEW_STATUS_MASTERED
        and rec.review_status != REVIEW_STATUS_MASTERED
    )
    updated = repository.update_wrong_question(user_id, wrong_id, fields)
    if should_emit_mastered:
        from app.modules.los import service as los_service
        try:
            los_service.record_event(
                user_id,
                event_name="solve.wrong_mastered",
                event_id=str(wrong_id),
                source_module="solve",
                payload={},
                occurred_at=updated.reviewed_at or updated.updated_at,
            )
        except Exception:
            logger.warning("los auto-instrument failed: %s", "solve.wrong_mastered", exc_info=True)
    db.session.commit()
    return {"wrong": _dump_wrong(updated)}


def _unlink_palace_resource(user_id, resource_type, resource_id):
    """跨模块联动解绑记忆宫殿关联物品（延迟导入避免与 palace/service.py 循环依赖）。"""
    from app.modules.palace import service as palace_service

    unlink_fn = getattr(palace_service, "unlink_by_resource", None)
    if callable(unlink_fn):
        unlink_fn(user_id, resource_type, resource_id)


def delete_wrong(user_id, wrong_id):
    """SLV-05：删除错题（事务内联动解绑宫殿关联物品，物品保留）。"""
    account_service.ensure_active_user(user_id)
    if not isinstance(wrong_id, int) or wrong_id < 1 or wrong_id > MAX_INT64:
        raise ApiError("NOT_FOUND", "错题不存在", 404)
    if not repository.delete_wrong_question(user_id, wrong_id):
        raise ApiError("NOT_FOUND", "错题不存在", 404)
    db.session.flush()
    _unlink_palace_resource(user_id, "wrong", wrong_id)
    db.session.commit()
    return {}


def get_linkable_resource(user_id, resource_type, resource_id):
    """跨模块只读归属：palace 链接错题用；不校验账号状态，非法/不存在一律 None。"""
    if not isinstance(resource_id, int) or resource_id < 1 or resource_id > MAX_INT64:
        return None
    if resource_type != "wrong":
        return None
    rec = repository.get_wrong_question(user_id, resource_id)
    if rec is None:
        return None
    return {"id": rec.id, "type": "wrong", "title": (rec.question_text or "")[:120], "content": rec.answer or ""}


def list_sessions(user_id, params):
    """SLV-06：解题历史分页（列表为精简摘要，不含 steps/answer/tags）。"""
    account_service.ensure_active_user(user_id)
    subject_tag = normalize_subject_filter(params.get("subject_tag"))
    rows, total = repository.list_solve_sessions(user_id, {
        "subject_tag": subject_tag,
        "page": params["page"],
        "page_size": params["page_size"],
    })
    return {"items": [_dump_session_summary(x) for x in rows], "total": total, "page": params["page"]}


def hints(user_id, payload, client_tz=None):
    """SLV-07：引导式分步求解。首次（question_text）生成三层并建 status='hinting' 草稿；
    后续（session_id）按层读缓存，不重复调 LLM/扣额度。绝不返回全解字段。"""
    account_service.ensure_active_user(user_id)
    level = payload["level"]

    if payload.get("session_id") is not None:
        rec = repository.get_solve_session(user_id, payload["session_id"])
        if rec is None or rec.status not in (STATUS_HINTING, STATUS_SOLVED):
            raise ApiError("NOT_FOUND", "解题记录不存在", 404)
        cached = rec.hints
        if isinstance(cached, list) and len(cached) == 3 and all(isinstance(x, str) and x for x in cached):
            return {"session_id": rec.id, "level": level, "hint": cached[level - 1], "total_levels": 3}
        # solved 老会话无 hints：复用生成流程，写回既有会话 hints，不新建草稿行
        question_text = rec.question_text or ""
        subject_tag = rec.subject_tag or ""
        stuck_point = None
        chosen_model = solve_settings.solve_llm_model()
        db.session.remove()
        full_text = ai_client.complete_chat(
            _build_hints_messages(question_text, subject_tag, stuck_point),
            user_id=user_id,
            client_tz=client_tz,
            model=chosen_model,
            max_tokens=solve_settings.solve_llm_max_tokens(),
            timeout=solve_settings.solve_llm_timeout_seconds(),
            mock_reply=json.dumps(SOLVE_HINTS_MOCK, ensure_ascii=False),
        )
        parsed = _parse_hints(full_text)
        try:
            fresh = repository.get_solve_session(user_id, payload["session_id"])
            if fresh is None:
                raise ApiError("NOT_FOUND", "解题记录不存在", 404)
            fresh.hints = parsed
            db.session.flush()
            db.session.commit()
        except Exception:
            db.session.rollback()
            raise
        return {"session_id": fresh.id, "level": level, "hint": parsed[level - 1], "total_levels": 3}

    question_text = payload["question_text"]
    subject_tag = normalize_subject_tag(payload.get("subject_tag"))
    stuck_point = payload.get("stuck_point")
    chosen_model = solve_settings.solve_llm_model()

    db.session.remove()
    full_text = ai_client.complete_chat(
        _build_hints_messages(question_text, subject_tag, stuck_point),
        user_id=user_id,
        client_tz=client_tz,
        model=chosen_model,
        max_tokens=solve_settings.solve_llm_max_tokens(),
        timeout=solve_settings.solve_llm_timeout_seconds(),
        mock_reply=json.dumps(SOLVE_HINTS_MOCK, ensure_ascii=False),
    )
    parsed = _parse_hints(full_text)

    try:
        rec = repository.create_solve_session(user_id, {
            "subject_tag": subject_tag,
            "source": SOURCE_MANUAL,
            "question_text": question_text,
            "image_url": "",
            "solution_steps": None,
            "final_answer": None,
            "knowledge_tags": None,
            "needs_review": False,
            "model": chosen_model,
            "status": STATUS_HINTING,
            "hints": parsed,
        })
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return {"session_id": rec.id, "level": level, "hint": parsed[level - 1], "total_levels": 3}


def variants(user_id, payload, client_tz=None):
    """SLV-08：变式题推荐。实时生成、即用即弃，不落库；归属校验 404 先于 LLM 且不扣额度。"""
    account_service.ensure_active_user(user_id)
    wrong_id = payload["wrong_id"]
    rec = repository.get_wrong_question(user_id, wrong_id)
    if rec is None:
        raise ApiError("NOT_FOUND", "错题不存在", 404)

    question_text = rec.question_text or ""
    subject_tag = rec.subject_tag or ""
    knowledge_tags = [x for x in (rec.knowledge_tags or []) if isinstance(x, str)]
    difficulty = payload["difficulty"]
    count = payload["count"]
    chosen_model = solve_settings.solve_llm_model()

    db.session.remove()
    full_text = ai_client.complete_chat(
        _build_variants_messages(question_text, subject_tag, knowledge_tags, difficulty, count),
        user_id=user_id,
        client_tz=client_tz,
        model=chosen_model,
        max_tokens=solve_settings.solve_llm_max_tokens(),
        timeout=solve_settings.solve_llm_timeout_seconds(),
        mock_reply=json.dumps(SOLVE_VARIANTS_MOCK, ensure_ascii=False),
    )
    parsed = _parse_variants(full_text)

    items = []
    for item in parsed[:count]:
        item_difficulty = item["difficulty"] if item["difficulty"] in ("same", "easier", "harder") else difficulty
        items.append({
            "question_text": item["question_text"],
            "answer": item["answer"],
            "solution_steps": item["solution_steps"],
            "knowledge_tags": item["knowledge_tags"],
            "difficulty": item_difficulty,
        })

    return {
        "wrong_id": wrong_id,
        "subject_tag": subject_tag or "",
        "knowledge_tags": knowledge_tags,
        "items": items,
    }


def _dump_export_ocr(r):
    """OCR 缓存记录导出序列化（ACC-08）。"""
    return {
        "id": r.id,
        "image_hash": r.image_hash,
        "image_url": r.image_url or "",
        "question_text": r.question_text or "",
        "uncertain_segments": [x for x in (r.uncertain_segments or []) if isinstance(x, str)],
        "created_at": iso_utc(r.created_at),
    }


def export_user_data(user_id):
    """ACC-08 只读导出钩子：sessions + wrongs + ocr_records + truncated；零写副作用（不鉴权、不落库、不调 LLM）。"""
    sessions, session_total = repository.list_solve_sessions(user_id, {"subject_tag": None, "page": 1, "page_size": 500})
    wrongs, wrong_total = repository.list_wrong_questions(user_id, {"subject_tag": None, "review_status": None, "page": 1, "page_size": 500})
    ocr_records, ocr_total = repository.list_ocr_records(user_id, {"page": 1, "page_size": 500})
    truncated = session_total > len(sessions) or wrong_total > len(wrongs) or ocr_total > len(ocr_records)
    return {
        "sessions": [_dump_session_summary(s) for s in sessions],
        "wrongs": [_dump_wrong(w) for w in wrongs],
        "ocr_records": [_dump_export_ocr(r) for r in ocr_records],
        "truncated": bool(truncated),
    }
