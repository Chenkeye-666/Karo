from conftest import ENDPOINTS, TZ_HEADER, auth, url_of


def _request(client, method, url, headers):
    if method == "GET":
        return client.get(url, headers=headers)
    if method == "DELETE":
        return client.delete(url, headers=headers)
    if method == "PATCH":
        return client.patch(url, json={}, headers=headers)
    if method == "PUT":
        return client.put(url, json={}, headers=headers)
    return client.post(url, json={}, headers=headers)


def test_unimplemented_endpoints_return_501_with_function_id(client, token):
    """status=todo 的端点必须返回 501，并在 message 中带功能号/负责人/规格书章节。"""
    for module, method, rule, fid, owner, sprint, spec, public, status in ENDPOINTS:
        if status == "done":
            continue
        headers = dict(TZ_HEADER) if public else auth(token)
        resp = _request(client, method, url_of(rule), headers)
        assert resp.status_code == 501, (method, rule, resp.status_code)
        error = resp.get_json()["error"]
        assert error["code"] == "NOT_IMPLEMENTED"
        assert fid in error["message"]
        assert "负责人 " + owner in error["message"]
        assert spec in error["message"]
