from conftest import TZ_HEADER, auth


def test_envelope_structure_for_422_and_401(client, token):
    resp_422 = client.post("/api/v1/solve/variants", json={}, headers=auth(token))
    resp_401 = client.post("/api/v1/solve/variants", json={}, headers=TZ_HEADER)
    for resp in (resp_422, resp_401):
        body = resp.get_json()
        assert set(body) == {"error", "meta"}
        assert set(body["error"]) == {"code", "message"}
        assert "server_time" in body["meta"]
    assert resp_422.get_json()["error"]["code"] == "VALIDATION_ERROR"
    assert resp_401.get_json()["error"]["code"] == "UNAUTHORIZED"
