from pathlib import Path
import re

import pytest

from app import _WECHAT_PATCH_PATHS
from conftest import ENDPOINTS, TZ_HEADER, url_of

CONTRACT_PATH = Path(__file__).resolve().parents[2] / "contracts" / "api.md"
_CONTRACT_LINE_RE = re.compile(
    r"^- (?:★ )?(?:ACC|TMR|TWN|BRN|SLV|PLS|LOS)-\d{2}\s+(GET|POST|PATCH|PUT|DELETE)\s+(/\S+)"
)


def _normalize_flask_rule(rule: str) -> str:
    return re.sub(r"<int:\w+>", "{id}", rule.removeprefix("/api/v1"))


def _normalize_contract_path(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "{id}", path)


def test_contract_endpoints_registered(app):
    registered = set()
    for rule in app.url_map.iter_rules():
        if not rule.rule.startswith("/api/v1/"):
            continue
        for method in rule.methods:
            if method in {"HEAD", "OPTIONS"}:
                continue
            registered.add((rule.rule, method))
    expected = {(e[2], e[1]) for e in ENDPOINTS}
    assert len(expected) == 71
    assert registered == expected


def test_contract_markdown_matches_flask_routes_exactly(app):
    """直接解析 code/contracts/api.md，校验 71 个 (method, path) 与 Flask 路由完全一致。"""
    md_endpoints = set()
    for line in CONTRACT_PATH.read_text(encoding="utf-8").splitlines():
        m = _CONTRACT_LINE_RE.match(line.strip())
        if m:
            md_endpoints.add((m.group(1), _normalize_contract_path(m.group(2))))

    flask_endpoints = set()
    for rule in app.url_map.iter_rules():
        if not rule.rule.startswith("/api/v1/"):
            continue
        for method in rule.methods:
            if method in {"HEAD", "OPTIONS"}:
                continue
            flask_endpoints.add((method, _normalize_flask_rule(rule.rule)))

    assert len(md_endpoints) == 71
    assert md_endpoints == flask_endpoints


def test_contract_done_and_todo_statuses_match_api_md():
    """校验 conftest.ENDPOINTS 的 done/todo 状态与 code/contracts/api.md 的「Sprint 后续」标记严格一致。"""
    md_is_future = {}
    for line in CONTRACT_PATH.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        m = _CONTRACT_LINE_RE.match(stripped)
        if m:
            key = (m.group(1), _normalize_contract_path(m.group(2)))
            md_is_future[key] = "Sprint 后续" in stripped

    assert len(md_is_future) == 71
    for _, method, rule, _, _, sprint, _, _, status in ENDPOINTS:
        key = (method, _normalize_flask_rule(rule))
        expected_status = "todo" if md_is_future[key] else "done"
        assert status == expected_status, f"{key} 状态漂移: conftest={status}, api.md={expected_status}"
        if expected_status == "todo":
            assert sprint == "后续", f"{key} 未实现端点 Sprint 应为「后续」，实际为 {sprint}"


def test_all_patch_routes_covered_by_wechat_override(app):
    """所有 PATCH 端点均须被微信 POST + X-HTTP-Method-Override: PATCH 白名单覆盖。"""
    patch_rules = [
        rule.rule
        for rule in app.url_map.iter_rules()
        if rule.rule.startswith("/api/v1/") and "PATCH" in rule.methods
    ]
    assert patch_rules
    for rule in patch_rules:
        sample = url_of(rule)
        assert _WECHAT_PATCH_PATHS.fullmatch(sample), f"PATCH 路由未纳入 _WECHAT_PATCH_PATHS 白名单：{rule}"


def test_route_count_and_seven_blueprints(app):
    rules = [r for r in app.url_map.iter_rules() if r.rule.startswith("/api/v1/")]
    assert len(rules) == 71
    assert set(app.blueprints) == {"account", "timer", "twin", "brain", "solve", "palace", "los"}


@pytest.mark.parametrize("endpoint", [e for e in ENDPOINTS if not e[7]], ids=lambda e: f"{e[1]} {e[2]}")
def test_all_protected_endpoints_require_auth_401(client, endpoint):
    """全部 68 个非公开端点无 Authorization 头必须返回 401 UNAUTHORIZED。"""
    _, method, rule, *_ = endpoint
    resp = client.open(url_of(rule), method=method, headers=TZ_HEADER)
    assert resp.status_code == 401
    assert resp.get_json()["error"]["code"] == "UNAUTHORIZED"


def test_unified_nine_subject_dictionary_guard():
    """V0.2 护栏：全站 9 科标准字典唯一真源与 timer.Subject 枚举严格对齐。"""
    from app.common.subjects import DEFAULT_SUBJECT_TAG, STANDARD_SUBJECTS, SUBJECT_ALIASES
    from app.modules.timer.models import Subject

    assert STANDARD_SUBJECTS == ("未分类", "数学", "英语", "政治", "专业课", "物理", "化学", "编程", "其他")
    assert SUBJECT_ALIASES == {"高数": "数学"}
    assert {DEFAULT_SUBJECT_TAG} | {s.value for s in Subject} == set(STANDARD_SUBJECTS)


def test_healthz_probe_requires_no_timezone_or_auth(client):
    """/healthz 探针不要求 X-Client-Timezone 与 JWT，且透传/生成 X-Request-Id。"""
    resp = client.get("/healthz", headers={"X-Request-Id": "probe-123"})
    assert resp.status_code == 200
    assert resp.headers.get("X-Request-Id") == "probe-123"
    body = resp.get_json()
    assert body["data"] == {"status": "ok"}
    assert body["meta"]["request_id"] == "probe-123"
