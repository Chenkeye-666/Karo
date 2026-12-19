"""全站统一科目标签字典（V0.2 基线唯一真源：timer / solve / brain 共用）。

写侧规则（normalize_subject_tag）：
  - 9 个标准一级科目：未分类 / 数学 / 英语 / 政治 / 专业课 / 物理 / 化学 / 编程 / 其他；
  - 历史别名兼容：「高数」自动映射为「数学」；
  - None / 空串 / 非法字符串静默降级为「未分类」（不报 422，兼容旧端与 TMR-04 契约）。

查侧筛选规则（normalize_subject_filter）：
  - None / 空串 / 空白 → None（表示不按科目筛选）；
  - 历史别名「高数」→「数学」（兼容旧客户端筛选）；
  - 未知科目原样透传，严禁降级为「未分类」（避免查未知科目误返回全部未分类记录）。
"""

DEFAULT_SUBJECT_TAG = "未分类"

STANDARD_SUBJECTS: tuple[str, ...] = (
    DEFAULT_SUBJECT_TAG,
    "数学",
    "英语",
    "政治",
    "专业课",
    "物理",
    "化学",
    "编程",
    "其他",
)

VALID_SUBJECT_SET: frozenset[str] = frozenset(STANDARD_SUBJECTS)

SUBJECT_ALIASES: dict[str, str] = {
    "高数": "数学",
}


def normalize_subject_tag(raw, *, default: str = DEFAULT_SUBJECT_TAG) -> str:
    """写侧规范化：去空白、映射历史别名、不在 9 科标准字典内则降级为 default（默认「未分类」）。"""
    if not isinstance(raw, str):
        return default
    cleaned = raw.strip()
    if not cleaned:
        return default
    mapped = SUBJECT_ALIASES.get(cleaned, cleaned)
    return mapped if mapped in VALID_SUBJECT_SET else default


def normalize_subject_filter(raw) -> str | None:
    """查侧规范化：空串/空白返回 None（不筛）；仅映射已知历史别名，未知值原样透传不降级。"""
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    return SUBJECT_ALIASES.get(cleaned, cleaned)
