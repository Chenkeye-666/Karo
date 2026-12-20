"""TMR-08 GET /timer/sessions 历史列表自测。"""


def _headers(token):
    return {
        "X-Client-Timezone": "Asia/Shanghai",
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
    }


def _create(client, token, payload):
    return client.post("/api/v1/timer/sessions", json=payload, headers=_headers(token))


def _complete(client, token, session_id):
    return client.post(
        f"/api/v1/timer/sessions/{session_id}/complete",
        json={},
        headers=_headers(token),
    )


def _list(client, token, query=""):
    return client.get(f"/api/v1/timer/sessions{query}", headers=_headers(token))


def test_list_empty_returns_empty(client, token):
    """无 completed/aborted 会话 → items=[]、total=0。"""
    resp = _list(client, token)
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["items"] == []
    assert data["total"] == 0


def test_list_orders_by_id_desc(client, token):
    """多条历史按 id 倒序（最新在前），total 是符合条件总数。"""
    for _ in range(3):
        s = _create(client, token, {"mode": "focus"})
        _complete(client, token, s.get_json()["data"]["session"]["id"])
    resp = _list(client, token)
    data = resp.get_json()["data"]
    assert data["total"] == 3
    ids = [item["id"] for item in data["items"]]
    assert ids == sorted(ids, reverse=True)


def test_list_filters_by_subject(client, token):
    """subject_tag 精确筛选：历史别名「高数」写/查均映射为「数学」，未知筛选词不回退未分类。"""
    s1 = _create(client, token, {"mode": "focus", "subject_tag": "高数"})
    _complete(client, token, s1.get_json()["data"]["session"]["id"])
    s2 = _create(client, token, {"mode": "focus", "subject_tag": "英语"})
    _complete(client, token, s2.get_json()["data"]["session"]["id"])
    s3 = _create(client, token, {"mode": "focus"})
    _complete(client, token, s3.get_json()["data"]["session"]["id"])

    resp = _list(client, token, "?subject_tag=高数")
    data = resp.get_json()["data"]
    assert data["total"] == 1
    assert data["items"][0]["subject_tag"] == "数学"

    resp_math = _list(client, token, "?subject_tag=数学")
    assert resp_math.get_json()["data"]["total"] == 1

    # 未知科目查询返回空集，严禁误捞出「未分类」记录
    resp_unknown = _list(client, token, "?subject_tag=火星文")
    assert resp_unknown.get_json()["data"]["total"] == 0


def test_list_excludes_ongoing(client, token):
    """ongoing 会话不进历史列表。"""
    _create(client, token, {"mode": "focus"})  # 不 complete，保持 ongoing
    resp = _list(client, token)
    data = resp.get_json()["data"]
    assert data["total"] == 0
    assert data["items"] == []


def test_list_is_user_scoped(client, token, app, other_user):
    """只返回当前用户的会话，不越权返回他人历史。"""
    from app.common.auth import create_token

    with app.app_context():
        other_token = create_token(2)
    s = _create(client, other_token, {"mode": "focus"})
    _complete(client, other_token, s.get_json()["data"]["session"]["id"])

    assert _list(client, other_token).get_json()["data"]["total"] == 1  # 他人数据确实写进库

    resp = _list(client, token)
    data = resp.get_json()["data"]
    assert data["total"] == 0
    assert data["items"] == []
