"""TMR-04 科目标签写入侧自测。

规则：合法枚举值原样落库；不传 / null / 空串 / 非法值 → 静默降级「未分类」，返回 201，不报 422。
"""

import pytest

from app.modules.timer.models import DEFAULT_SUBJECT_TAG, Subject


def _headers(token):
    return {
        "X-Client-Timezone": "Asia/Shanghai",
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
    }


def _create(client, token, payload):
    return client.post("/api/v1/timer/sessions", json=payload, headers=_headers(token))


def test_subject_enum_members():
    """枚举成员与默认常量符合 V0.2 统一 9 科定稿。"""
    assert {s.value for s in Subject} == {"数学", "英语", "政治", "专业课", "物理", "化学", "编程", "其他"}
    assert DEFAULT_SUBJECT_TAG == "未分类"


@pytest.mark.parametrize("subject", ["未分类", "数学", "英语", "政治", "专业课", "物理", "化学", "编程", "其他"])
def test_valid_subject_persisted(client, token, subject):
    """9 个标准科目原样落库。"""
    resp = _create(client, token, {"mode": "focus", "subject_tag": subject})
    assert resp.status_code == 201
    assert resp.get_json()["data"]["session"]["subject_tag"] == subject


def test_legacy_gaoshu_mapped_to_math(client, token):
    """历史别名「高数」兼容自动映射为「数学」。"""
    resp = _create(client, token, {"mode": "focus", "subject_tag": "高数"})
    assert resp.status_code == 201
    assert resp.get_json()["data"]["session"]["subject_tag"] == "数学"


def test_missing_subject_defaults_to_uncategorized(client, token):
    """不传 subject_tag → 未分类。"""
    resp = _create(client, token, {"mode": "focus"})
    assert resp.status_code == 201
    assert resp.get_json()["data"]["session"]["subject_tag"] == "未分类"


def test_null_subject_defaults_to_uncategorized(client, token):
    """subject_tag=null → 未分类。"""
    resp = _create(client, token, {"mode": "focus", "subject_tag": None})
    assert resp.status_code == 201
    assert resp.get_json()["data"]["session"]["subject_tag"] == "未分类"


def test_empty_subject_defaults_to_uncategorized(client, token):
    """空串 → 未分类。"""
    resp = _create(client, token, {"mode": "focus", "subject_tag": ""})
    assert resp.status_code == 201
    assert resp.get_json()["data"]["session"]["subject_tag"] == "未分类"


def test_invalid_subject_degrades_to_uncategorized(client, token):
    """非法科目静默降级未分类；关键：仍是 201，不是 422。"""
    resp = _create(client, token, {"mode": "focus", "subject_tag": "火星文"})
    assert resp.status_code == 201
    assert resp.get_json()["data"]["session"]["subject_tag"] == "未分类"
