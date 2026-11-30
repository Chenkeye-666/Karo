import jwt
import pytest

from app.extensions import db
from app.modules.account import repository, service
from app.modules.account.models import UserAccount, UserDevice, UserProfile
from conftest import TZ_HEADER


@pytest.fixture(autouse=True)
def _reset_otp_store():
    repository.clear_otp_store()
    yield
    repository.clear_otp_store()


def _send(client, phone):
    return client.post("/api/v1/account/otp/send", json={"phone": phone}, headers=TZ_HEADER)


def _login(client, phone, code, **extra):
    return client.post("/api/v1/account/login", json={"phone": phone, "code": code, **extra}, headers=TZ_HEADER)


def test_send_otp_success_rate_limit_and_prod(client, monkeypatch):
    resp = _send(client, "13800138000")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["data"]["expires_in"] == 300
    assert len(body["data"]["dev_code"]) == 6 and body["data"]["dev_code"].isdigit()
    assert body["meta"]["timezone"] == "Asia/Shanghai"

    again = _send(client, "13800138000")
    assert again.status_code == 429 and again.get_json()["error"]["code"] == "OTP_TOO_FREQUENT"

    monkeypatch.setenv("KARO_ENV", "prod")
    prod = _send(client, "13800138001")
    assert prod.status_code == 200 and prod.get_json()["data"] == {"expires_in": 300}


@pytest.mark.parametrize("payload", [{}, {"phone": "12345"}, {"phone": "23800138000"}, {"phone": "1380013800a"}])
def test_send_otp_invalid_phone_422(client, payload):
    resp = client.post("/api/v1/account/otp/send", json=payload, headers=TZ_HEADER)
    assert resp.status_code == 422 and resp.get_json()["error"]["code"] == "VALIDATION_ERROR"


def test_login_first_and_repeat_and_no_replay(app, client):
    phone = "13900139000"
    code = _send(client, phone).get_json()["data"]["dev_code"]

    resp = _login(client, phone, code, device_id="wx-dev-1", platform="miniprogram")
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["is_new"] is True
    assert data["user"]["phone"] == phone and data["user"]["nickname"] == "备考同学9000"
    assert data["user"]["last_login_at"].endswith("Z")

    decoded = jwt.decode(data["access_token"], app.config["SECRET_KEY"], algorithms=["HS256"])
    assert int(decoded["sub"]) == data["user"]["id"]

    with app.app_context():
        assert db.session.query(UserAccount).count() == 1
        assert db.session.query(UserProfile).filter_by(user_id=data["user"]["id"]).count() == 1
        assert db.session.query(UserDevice).filter_by(user_id=data["user"]["id"], device_id="wx-dev-1").count() == 1

    # 同验证码不可重放
    replay = _login(client, phone, code)
    assert replay.status_code == 400 and replay.get_json()["error"]["code"] == "OTP_INVALID"

    # 老用户再次登录 is_new=False 且不重复建 profile
    repository.clear_otp_store()
    code2 = _send(client, phone).get_json()["data"]["dev_code"]
    data2 = _login(client, phone, code2).get_json()["data"]
    assert data2["is_new"] is False and data2["user"]["id"] == data["user"]["id"]
    with app.app_context():
        assert db.session.query(UserProfile).filter_by(user_id=data["user"]["id"]).count() == 1


def test_login_wrong_code_expired_locked_and_422(app, client, monkeypatch):
    phone = "13700137000"
    t0 = 1_700_000_000.0
    monkeypatch.setattr(service.time, "time", lambda: t0)
    code = _send(client, phone).get_json()["data"]["dev_code"]
    wrong = "000000" if code != "000000" else "111111"

    for _ in range(service.OTP_MAX_ATTEMPTS):
        r = _login(client, phone, wrong)
        assert r.status_code == 400 and r.get_json()["error"]["code"] == "OTP_INVALID"
    assert _login(client, phone, code).status_code == 400

    # 超 300 秒过期
    monkeypatch.setattr(service.time, "time", lambda: t0 + 100.0)
    code2 = _send(client, phone).get_json()["data"]["dev_code"]
    monkeypatch.setattr(service.time, "time", lambda: t0 + 401.0)
    expired = _login(client, phone, code2)
    assert expired.status_code == 400 and expired.get_json()["error"]["code"] == "OTP_INVALID"

    # 锁定账号返回 401；非法入参返回 422
    monkeypatch.setattr(service.time, "time", lambda: t0 + 500.0)
    code3 = _send(client, phone).get_json()["data"]["dev_code"]
    uid = _login(client, phone, code3).get_json()["data"]["user"]["id"]
    with app.app_context():
        db.session.get(UserAccount, uid).status = "locked"
        db.session.commit()
    monkeypatch.setattr(service.time, "time", lambda: t0 + 600.0)
    code4 = _send(client, phone).get_json()["data"]["dev_code"]
    locked = _login(client, phone, code4)
    assert locked.status_code == 401 and locked.get_json()["error"]["code"] == "UNAUTHORIZED"

    bad = _login(client, phone, "123")
    assert bad.status_code == 422 and bad.get_json()["error"]["code"] == "VALIDATION_ERROR"
