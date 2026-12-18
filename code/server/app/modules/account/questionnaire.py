"""25 题注册画像问卷定义、校验与标签聚合引擎（ACC-04 / ACC-05）。

严格对齐《注册画像问卷（数字孪生学伴 · 初始用户画像采集）》：
- 5 个分区（Q1-Q25）：单选 / 多选 / 量表（1-5）；
- 允许跳过（None / "" / "未知" / []），跳过题在 structured 中记为 "未知"，不写入推荐标签；
- 同时产出：
  1. 落库 5 类标签数组（personality / habits / aesthetic / weakness / emotion_tendency）；
  2. §5.1 结构化画像 structured（goal / habits / personality / emotion / aesthetic / weakness / relation）；
  3. §4.1 关键派生标签 derived_tags（计划型/随机型/高拖延/低拖延/恢复弱/抗拒催促/鞭策型/鼓励型/启动难/免打扰）。
"""

import re

from marshmallow import ValidationError

UNKNOWN_LABEL = "未知"
EXPECTED_QIDS = tuple(f"Q{i}" for i in range(1, 26))


def _norm_text(text):
    """归一化中文与数字间空格差异，例如 '1 个月内' 与 '1个月内' 视为等价。"""
    return re.sub(r"\s+", "", text.strip())


def _single(qid, group, field, col, mapping, derived=None):
    return {
        "id": qid,
        "type": "single",
        "group": group,
        "field": field,
        "col": col,
        "options": mapping,
        "norm_map": {
            **{_norm_text(k): v for k, v in mapping.items()},
            **{_norm_text(v): v for v in mapping.values()},
        },
        "derived": derived or {},
    }


def _multi(qid, group, field, col, options):
    return {
        "id": qid,
        "type": "multi",
        "group": group,
        "field": field,
        "col": col,
        "options": options,
        "norm_map": {_norm_text(opt): opt for opt in options},
    }


def _scale(qid, group, field, col, min_val=1, max_val=5):
    return {
        "id": qid,
        "type": "scale",
        "group": group,
        "field": field,
        "col": col,
        "min": min_val,
        "max": max_val,
    }


QUESTIONS = {
    # A. 基础信息与目标（Q1-Q5）
    "Q1": _single(
        "Q1", "goal", "stage", "habits",
        {"高中在读": "高中", "大学本科在读": "本科", "考研/考公备考": "备考", "已工作在职提升": "在职", "其他": "其他"},
    ),
    "Q2": _single(
        "Q2", "goal", "major_track", "habits",
        {x: x for x in ["理工科", "经管类", "人文社科", "医学与生命科学", "艺术与设计", "其他"]},
    ),
    "Q3": _single(
        "Q3", "goal", "goal", "habits",
        {x: x for x in ["考研/升学", "考公/考编", "求职与技能提升", "考证/语言考试", "日常课程作业", "长期自我提升"]},
    ),
    "Q4": _single(
        "Q4", "goal", "goal_deadline", "habits",
        {"1个月内": "1m", "3个月内": "3m", "半年内": "6m", "1年左右": "1y", "1年以上或长期": "long"},
    ),
    "Q5": _single(
        "Q5", "goal", "daily_hours", "habits",
        {x: x for x in ["不足1小时", "1-2小时", "2-4小时", "4-6小时", "6小时以上"]},
    ),
    # B. 学习习惯与节奏（Q6-Q11）
    "Q6": _single(
        "Q6", "habits", "best_time", "habits",
        {x: x for x in ["清晨", "上午", "下午", "晚上", "深夜", "不固定"]},
    ),
    "Q7": _single(
        "Q7", "habits", "focus_span", "habits",
        {x: x for x in ["15分钟以内", "25分钟左右", "45分钟左右", "1小时左右", "1小时以上"]},
    ),
    "Q8": _single(
        "Q8", "habits", "plan_style", "habits",
        {
            "列详细计划并执行": "计划型",
            "列计划但常调整": "弹性型",
            "想到什么做什么": "随机型",
            "靠截止日期驱动": "截止驱动",
            "基本不计划": "无计划",
        },
        derived={"计划型": "计划型", "随机型": "随机型"},
    ),
    "Q9": _scale("Q9", "habits", "procrastination", "habits", 1, 5),
    "Q10": _single(
        "Q10", "habits", "env_pref", "habits",
        {x: x for x in ["绝对安静", "轻音乐/白噪音", "有人一起学的氛围", "咖啡馆等背景人声", "户外自然环境"]},
    ),
    "Q11": _multi(
        "Q11", "habits", "note_style", "habits",
        ["手写笔记", "电子文档", "思维导图", "拍照/截图存档", "录音", "几乎不做笔记"],
    ),
    # C. 性格与情绪（Q12-Q17）
    "Q12": _single(
        "Q12", "personality", "energy", "personality",
        {"独处放空": "独处型", "找朋友聊天": "社交型", "运动": "运动型", "刷手机娱乐": "娱乐型", "睡一觉": "休息型"},
    ),
    "Q13": _single(
        "Q13", "emotion", "block_reaction", "emotion_tendency",
        {x: x for x in ["立刻查资料搜答案", "先自己再想一会儿", "问同学老师", "烦躁想跳过", "先放着等会再说"]},
    ),
    "Q14": _single(
        "Q14", "emotion", "setback_recovery", "emotion_tendency",
        {x: x for x in ["很快调整继续", "低落一阵但能恢复", "自责很久", "想找人倾诉", "摆烂逃避"]},
        derived={"自责很久": "恢复弱", "摆烂逃避": "恢复弱"},
    ),
    "Q15": _single(
        "Q15", "personality", "pressure_style", "personality",
        {x: x for x in ["越压越有动力", "压力适中才发挥", "容易焦虑失眠", "会逃避拖延", "表面平静内心紧张"]},
    ),
    "Q16": _single(
        "Q16", "emotion", "push_reaction", "emotion_tendency",
        {x: x for x in ["被催更有动力", "有点用但别太频繁", "会反感逆反", "无所谓", "反而更焦虑"]},
        derived={"会反感逆反": "抗拒催促"},
    ),
    "Q17": _single(
        "Q17", "personality", "motivation_style", "personality",
        {x: x for x in ["温柔鼓励", "直接鞭策", "理性分析讲道理", "用数据和进步说话", "陪伴式默默支持"]},
        derived={"直接鞭策": "鞭策型", "温柔鼓励": "鼓励型"},
    ),
    # D. 学习风格与审美（Q18-Q21）
    "Q18": _multi(
        "Q18", "aesthetic", "learning_style", "aesthetic",
        ["图文图表", "文字阅读", "视频动画讲解", "动手做题", "听别人讲", "口诀联想"],
    ),
    "Q19": _single(
        "Q19", "aesthetic", "scene_pref", "aesthetic",
        {x: x for x in ["星空图书馆", "海边书桌", "森林树屋", "日式教室", "未来科技舱", "复古暖灯书房"]},
    ),
    "Q20": _single(
        "Q20", "aesthetic", "avatar_style", "aesthetic",
        {x: x for x in ["可爱治愈", "清爽帅气", "温柔知性", "元气活泼", "冷峻酷感", "简约中性"]},
    ),
    "Q21": _single(
        "Q21", "aesthetic", "color_pref", "aesthetic",
        {x: x for x in ["冷色蓝紫", "暖色棕黄", "自然绿", "深色模式", "浅色明亮"]},
    ),
    # E. 弱点与陪伴需求（Q22-Q25）
    "Q22": _multi(
        "Q22", "weakness", "subject", "weakness",
        ["数学与逻辑推导", "理科计算", "编程技术", "语言与记忆背诵", "写作表达", "暂时都还行"],
    ),
    "Q23": _single(
        "Q23", "weakness", "point", "weakness",
        {x: x for x in ["开始之前启动难", "遇到难题", "长时间坚持", "复习巩固", "被手机分心", "计划易执行难"]},
        derived={"开始之前启动难": "启动难"},
    ),
    "Q24": _single(
        "Q24", "relation", "companion_action", "emotion_tendency",
        {x: x for x in ["立刻提醒拉回", "温和提示", "用目标后果提醒", "先让我休息再叫我", "不用提醒"]},
        derived={"不用提醒": "免打扰"},
    ),
    "Q25": _single(
        "Q25", "relation", "type", "personality",
        {x: x for x in ["并肩的同学", "督促的老师", "懂你的朋友", "理想中的自己", "理性的教练"]},
    ),
}


def _normalize_qid(raw):
    if isinstance(raw, int) and not isinstance(raw, bool):
        qid = f"Q{raw}"
    elif isinstance(raw, str):
        s = raw.strip().upper()
        qid = f"Q{s}" if s.isdigit() else s
    else:
        return None
    return qid if qid in QUESTIONS else None


def _is_skipped(value):
    if value is None:
        return True
    if isinstance(value, str) and value.strip() in ("", UNKNOWN_LABEL):
        return True
    if isinstance(value, list) and len(value) == 0:
        return True
    return False


def _append_unique(items, tag):
    if tag and tag not in items:
        items.append(tag)


def aggregate_answers(answers):
    """校验 25 题答案并聚合为 5 类标签、结构化画像与派生标签；不合法抛 ValidationError。"""
    seen = set()
    tags = {
        "personality": [],
        "habits": [],
        "aesthetic": [],
        "weakness": [],
        "emotion_tendency": [],
    }
    structured = {
        "goal": {},
        "habits": {},
        "personality": {},
        "emotion": {},
        "aesthetic": {},
        "weakness": {},
        "relation": {},
    }
    derived_tags = []
    errors = []

    for idx, item in enumerate(answers):
        if not isinstance(item, dict):
            errors.append(f"第 {idx + 1} 项必须是对象")
            continue
        raw_qid = item.get("question_id") if "question_id" in item else item.get("id")
        qid = _normalize_qid(raw_qid)
        if qid is None:
            errors.append(f"第 {idx + 1} 项 question_id 非法（须为 Q1-Q25）")
            continue
        if qid in seen:
            errors.append(f"{qid} 重复提交")
            continue
        seen.add(qid)

        q = QUESTIONS[qid]
        raw_val = item.get("value") if "value" in item else item.get("answer")

        if _is_skipped(raw_val):
            structured[q["group"]][q["field"]] = UNKNOWN_LABEL
            continue

        if q["type"] == "single":
            if not isinstance(raw_val, str):
                errors.append(f"{qid} 单选题答案必须是字符串")
                continue
            mapped = q["norm_map"].get(_norm_text(raw_val))
            if mapped is None:
                errors.append(f"{qid} 选项不合法: {raw_val}")
                continue
            structured[q["group"]][q["field"]] = mapped
            _append_unique(tags[q["col"]], mapped)
            d_tag = q["derived"].get(mapped)
            if d_tag:
                _append_unique(tags[q["col"]], d_tag)
                _append_unique(derived_tags, d_tag)

        elif q["type"] == "multi":
            if not isinstance(raw_val, list):
                errors.append(f"{qid} 多选题答案必须是数组")
                continue
            selected = []
            for opt in raw_val:
                if not isinstance(opt, str):
                    errors.append(f"{qid} 多选题选项必须是字符串")
                    break
                mapped = q["norm_map"].get(_norm_text(opt))
                if mapped is None:
                    errors.append(f"{qid} 选项不合法: {opt}")
                    break
                _append_unique(selected, mapped)
            else:
                structured[q["group"]][q["field"]] = selected
                for tag in selected:
                    _append_unique(tags[q["col"]], tag)

        elif q["type"] == "scale":
            if isinstance(raw_val, bool) or not isinstance(raw_val, int):
                errors.append(f"{qid} 量表题答案必须是 1-5 的整数")
                continue
            if not (q["min"] <= raw_val <= q["max"]):
                errors.append(f"{qid} 量表题分值须在 {q['min']}-{q['max']} 之间")
                continue
            structured[q["group"]][q["field"]] = raw_val
            if raw_val <= 2:
                level = "低拖延"
                _append_unique(derived_tags, level)
            elif raw_val == 3:
                level = "中拖延"
            else:
                level = "高拖延"
                _append_unique(derived_tags, level)
            _append_unique(tags[q["col"]], level)

    missing = [qid for qid in EXPECTED_QIDS if qid not in seen]
    if missing:
        errors.append(f"缺少题目: {', '.join(missing[:5])}" + ("..." if len(missing) > 5 else ""))

    if errors:
        raise ValidationError({"answers": errors})

    return {"tags": tags, "structured": structured, "derived_tags": derived_tags}


def next_questionnaire_version(current_version, requested_version=None):
    """计算重测/提交后的版本号，确保重测时版本号严格递增且不超 VARCHAR(16)（v0 -> v1 -> v2 ...）。"""
    cur_match = re.fullmatch(r"v(\d+)", (current_version or "v0").strip().lower(), re.ASCII)
    cur_num = int(cur_match.group(1)) if cur_match else 0

    req = (requested_version or "").strip()
    if req:
        req_match = re.fullmatch(r"v([1-9]\d{0,6})", req.lower(), re.ASCII)
        if req_match:
            req_num = int(req_match.group(1))
            if req_num > cur_num:
                return f"v{req_num}"
    next_num = min(cur_num + 1, 9_999_999)
    return f"v{next_num}"
