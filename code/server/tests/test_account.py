from datetime import timedelta

import jwt
import pytest

from app.common.auth import create_token
from app.extensions import db
from app.modules.account import repository, service
from app.modules.account.models import UserAccount, UserDevice, UserOAuth, UserProfile, utcnow_naive
from conftest import TZ_HEADER, auth


@pytest.fixture(autouse=True)
def _reset_otp_store():
    repository.clear_otp_store()
    yield
    repository.clear_otp_store()


def _send(client, phone):
    return client.post("/api/v1/account/otp/send", json={"phone": phone}, headers=TZ_HEADER)


def _login(client, phone, code, **extra):
    return client.post("/api/v1/account/login", json={"phone": phone, "code": code, **extra}, headers=TZ_HEADER)


def test_send_otp_success_rate_limit_and_prod(app, client, monkeypatch):
    resp = _send(client, "13800138000")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["data"]["expires_in"] == 300
    assert len(body["data"]["dev_code"]) == 6 and body["data"]["dev_code"].isdigit()
    assert body["meta"]["timezone"] == "Asia/Shanghai"

    again = _send(client, "13800138000")
    assert again.status_code == 429 and again.get_json()["error"]["code"] == "OTP_TOO_FREQUENT"

    # 显式关闭 ALLOW_DEV_OTP 时不回传 dev_code
    monkeypatch.setitem(app.config, "ALLOW_DEV_OTP", False)
    prod = _send(client, "13800138001")
    assert prod.status_code == 200 and prod.get_json()["data"] == {"expires_in": 300}

    # 非 TESTING 态走显式开发白名单：production / prod / staging / 未知值均不回传，仅 development/dev/local 等回传
    monkeypatch.setitem(app.config, "ALLOW_DEV_OTP", True)
    monkeypatch.setitem(app.config, "TESTING", False)
    for idx, env_val in enumerate(("production", "prod", "staging", "")):
        monkeypatch.setitem(app.config, "ENV", env_val)
        r = _send(client, f"1380013801{idx}")
        assert r.status_code == 200 and r.get_json()["data"] == {"expires_in": 300}

    monkeypatch.setitem(app.config, "ENV", "development")
    dev_r = _send(client, "13800138020")
    assert dev_r.status_code == 200 and len(dev_r.get_json()["data"]["dev_code"]) == 6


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


def _login_user(client, phone, **extra):
    code = _send(client, phone).get_json()["data"]["dev_code"]
    return _login(client, phone, code, **extra).get_json()["data"]


def test_me_requires_auth_and_handles_missing_or_locked(app, client):
    assert client.get("/api/v1/account/me", headers=TZ_HEADER).status_code == 401
    assert client.patch("/api/v1/account/me", json={"nickname": "小王"}, headers=TZ_HEADER).status_code == 401

    with app.app_context():
        ghost_token = create_token(99999)
    assert client.get("/api/v1/account/me", headers=auth(ghost_token)).status_code == 404
    assert client.patch("/api/v1/account/me", json={"nickname": "小王"}, headers=auth(ghost_token)).status_code == 404

    login_data = _login_user(client, "13500135000")
    with app.app_context():
        db.session.get(UserAccount, login_data["user"]["id"]).status = "locked"
        db.session.commit()
    assert client.get("/api/v1/account/me", headers=auth(login_data["access_token"])).status_code == 401
    assert client.patch("/api/v1/account/me", json={"nickname": "小王"}, headers=auth(login_data["access_token"])).status_code == 401


def test_me_read_update_whitelist_validation_and_isolation(client):
    u1 = _login_user(client, "13500135001")
    u2 = _login_user(client, "13500135002")
    h1, h2 = auth(u1["access_token"]), auth(u2["access_token"])

    # 仅允许白名单 5 字段更新，非法/越权字段（phone/status/id）被忽略
    patch = {
        "nickname": "考研冲刺人",
        "avatar_url": "https://cdn.example.com/a.png",
        "grade": "大三",
        "major": "计算机科学",
        "goal": "2027 一战上岸",
        "phone": "19999999999",
        "status": "deleted",
        "id": u2["user"]["id"],
    }
    upd = client.patch("/api/v1/account/me", json=patch, headers=h1)
    assert upd.status_code == 200
    updated = upd.get_json()["data"]
    assert updated["nickname"] == "考研冲刺人"
    assert updated["avatar_url"] == "https://cdn.example.com/a.png"
    assert updated["grade"] == "大三"
    assert updated["major"] == "计算机科学"
    assert updated["goal"] == "2027 一战上岸"
    assert updated["phone"] == "13500135001"
    assert updated["status"] == "active"

    # 写后回读一致，且不影响其他用户
    me1 = client.get("/api/v1/account/me", headers=h1).get_json()["data"]
    me2 = client.get("/api/v1/account/me", headers=h2).get_json()["data"]
    assert me1 == updated
    assert me2["id"] == u2["user"]["id"] and me2["nickname"] == "备考同学5002"

    # 25 字昵称触发 422 且不落库
    too_long = client.patch("/api/v1/account/me", json={"nickname": "一" * 25}, headers=h1)
    assert too_long.status_code == 422 and too_long.get_json()["error"]["code"] == "VALIDATION_ERROR"
    assert client.get("/api/v1/account/me", headers=h1).get_json()["data"]["nickname"] == "考研冲刺人"


def test_profile_and_privacy_read_update_and_validation(client):
    assert client.get("/api/v1/account/profile", headers=TZ_HEADER).status_code == 401
    assert client.put("/api/v1/account/privacy", json={"show_online": False}, headers=TZ_HEADER).status_code == 401

    u1 = _login_user(client, "13400134001")
    u2 = _login_user(client, "13400134002")
    h1, h2 = auth(u1["access_token"]), auth(u2["access_token"])

    # 默认画像：五类标签空数组 + 嵌套 privacy 默认全 True
    prof = client.get("/api/v1/account/profile", headers=h1)
    assert prof.status_code == 200
    assert prof.get_json()["data"] == {
        "personality": [],
        "habits": [],
        "aesthetic": [],
        "weakness": [],
        "emotion_tendency": [],
        "questionnaire_version": "v0",
        "completed_at": None,
        "privacy": {"show_online": True, "personalized_rec": True, "push_enabled": True},
    }

    # 空 patch / 仅未知字段 / 非布尔类型 均返回 422
    for bad_body in [{}, {"unknown_key": True}, {"show_online": "not-a-bool"}]:
        r = client.put("/api/v1/account/privacy", json=bad_body, headers=h1)
        assert r.status_code == 422 and r.get_json()["error"]["code"] == "VALIDATION_ERROR"

    # 按字段局部更新，只返回隐私块且回读一致、不影响其他用户
    upd = client.put("/api/v1/account/privacy", json={"show_online": False, "push_enabled": False}, headers=h1)
    assert upd.status_code == 200
    assert upd.get_json()["data"] == {"show_online": False, "personalized_rec": True, "push_enabled": False}
    assert client.get("/api/v1/account/profile", headers=h1).get_json()["data"]["privacy"] == upd.get_json()["data"]
    assert client.get("/api/v1/account/profile", headers=h2).get_json()["data"]["privacy"]["show_online"] is True


def test_devices_list_order_revoked_and_isolation(app, client):
    assert client.get("/api/v1/account/devices", headers=TZ_HEADER).status_code == 401

    phone1, phone2 = "13300133001", "13300133002"
    c1 = _send(client, phone1).get_json()["data"]["dev_code"]
    u1 = _login(client, phone1, c1, device_id="dev-old", platform="ios").get_json()["data"]
    h1 = auth(u1["access_token"])

    # 同一用户换第二个设备登录，应返回 2 条且按最近活跃倒序
    repository.clear_otp_store()
    c2 = _send(client, phone1).get_json()["data"]["dev_code"]
    u2 = _login(client, phone1, c2, device_id="dev-new", platform="android").get_json()["data"]
    h2 = auth(u2["access_token"])

    # 另一用户登录不串数据
    c3 = _send(client, phone2).get_json()["data"]["dev_code"]
    _login(client, phone2, c3, device_id="dev-other", platform="miniprogram")

    # 明确拉大活跃时间差以验证倒序排列
    with app.app_context():
        old_dev = db.session.query(UserDevice).filter_by(user_id=u1["user"]["id"], device_id="dev-old").one()
        old_dev.last_active_at = utcnow_naive() - timedelta(hours=1)
        db.session.commit()

    resp = client.get("/api/v1/account/devices", headers=h1)
    assert resp.status_code == 200
    items = resp.get_json()["data"]["items"]
    assert [d["device_id"] for d in items] == ["dev-new", "dev-old"]
    assert items[0]["platform"] == "android" and items[0]["last_active_at"].endswith("Z")

    # 已下线（revoked_at 非空）的设备不再返回，且其旧 token 立即 401
    with app.app_context():
        old_dev = db.session.query(UserDevice).filter_by(user_id=u1["user"]["id"], device_id="dev-old").one()
        old_dev.revoked_at = utcnow_naive()
        db.session.commit()
    assert client.get("/api/v1/account/devices", headers=h1).status_code == 401
    after_revoke = client.get("/api/v1/account/devices", headers=h2).get_json()["data"]["items"]
    assert [d["device_id"] for d in after_revoke] == ["dev-new"]


def _sample_25_answers(**overrides):
    """《注册画像问卷》§5.2 完整 25 题示例答案，可按题号覆盖。"""
    base = {
        "Q1": "大学本科在读",
        "Q2": "理工科",
        "Q3": "考研/升学",
        "Q4": "1 年左右",
        "Q5": "2-4 小时",
        "Q6": "晚上",
        "Q7": "45 分钟左右",
        "Q8": "列计划但常调整",
        "Q9": 4,
        "Q10": "有人一起学的氛围",
        "Q11": ["电子文档", "思维导图"],
        "Q12": "独处放空",
        "Q13": "先自己再想一会儿",
        "Q14": "低落一阵但能恢复",
        "Q15": "容易焦虑失眠",
        "Q16": "有点用但别太频繁",
        "Q17": "温柔鼓励",
        "Q18": ["图文图表", "动手做题"],
        "Q19": "星空图书馆",
        "Q20": "温柔知性",
        "Q21": "冷色蓝紫",
        "Q22": ["数学与逻辑推导"],
        "Q23": "长时间坚持",
        "Q24": "温和提示",
        "Q25": "理想中的自己",
    }
    base.update(overrides)
    return [{"question_id": f"Q{i}", "value": base[f"Q{i}"]} for i in range(1, 26)]


def test_questionnaire_submit_retake_and_skip(client):
    assert client.post("/api/v1/account/questionnaire", json={}, headers=TZ_HEADER).status_code == 401

    u1 = _login_user(client, "13200132001")
    u2 = _login_user(client, "13200132002")
    h1, h2 = auth(u1["access_token"]), auth(u2["access_token"])

    # 先改一次隐私，确认提交问卷不会冲掉已有隐私设置
    client.put("/api/v1/account/privacy", json={"show_online": False}, headers=h1)

    # 首次提交（ACC-04）
    r1 = client.post("/api/v1/account/questionnaire", json={"answers": _sample_25_answers()}, headers=h1)
    assert r1.status_code == 200
    d1 = r1.get_json()["data"]
    assert d1["questionnaire_version"] == "v1"
    assert d1["completed_at"].endswith("Z")
    assert d1["privacy"]["show_online"] is False
    for col in ("personality", "habits", "aesthetic", "weakness", "emotion_tendency"):
        assert len(d1[col]) > 0
    assert d1["structured"]["goal"] == {
        "stage": "本科",
        "major_track": "理工科",
        "goal": "考研/升学",
        "goal_deadline": "1y",
        "daily_hours": "2-4小时",
    }
    assert d1["structured"]["habits"]["plan_style"] == "弹性型"
    assert d1["structured"]["habits"]["procrastination"] == 4
    assert d1["structured"]["personality"]["energy"] == "独处型"
    assert d1["structured"]["aesthetic"]["scene_pref"] == "星空图书馆"
    assert d1["structured"]["relation"] == {"companion_action": "温和提示", "type": "理想中的自己"}
    assert set(d1["derived_tags"]) == {"高拖延", "鼓励型"}

    # GET /account/profile 回读一致且不影响 u2
    prof1 = client.get("/api/v1/account/profile", headers=h1).get_json()["data"]
    assert prof1["questionnaire_version"] == "v1" and "高拖延" in prof1["habits"] and "鼓励型" in prof1["personality"]
    assert client.get("/api/v1/account/profile", headers=h2).get_json()["data"]["questionnaire_version"] == "v0"

    # 重测（ACC-05）：触发全部 §4.1 关键标签 + 跳题记为“未知”，即便仍传 v1 也严格递增为 v2
    retake_answers = _sample_25_answers(
        Q8="列详细计划并执行",
        Q9=2,
        Q14="自责很久",
        Q16="会反感逆反",
        Q17="直接鞭策",
        Q21=None,
        Q22=[],
        Q23="开始之前启动难",
        Q24="不用提醒",
    )
    r2 = client.post(
        "/api/v1/account/questionnaire",
        json={"answers": retake_answers, "questionnaire_version": "v1"},
        headers=h1,
    )
    assert r2.status_code == 200
    d2 = r2.get_json()["data"]
    assert d2["questionnaire_version"] == "v2"
    assert d2["structured"]["aesthetic"]["color_pref"] == "未知"
    assert d2["structured"]["weakness"]["subject"] == "未知"
    assert "未知" not in d2["aesthetic"] and "未知" not in d2["weakness"]
    assert set(d2["derived_tags"]) == {"计划型", "低拖延", "恢复弱", "抗拒催促", "鞭策型", "启动难", "免打扰"}


def test_questionnaire_validation_422_does_not_persist(client):
    u = _login_user(client, "13200132003")
    h = auth(u["access_token"])

    # 题数不足 / 非法选项 / 量表越界 / 布尔量表 / 重复题号 / 非对象元素
    bad_cases = [
        {"answers": _sample_25_answers()[:24]},
        {"answers": _sample_25_answers(Q1="不存在的阶段")},
        {"answers": _sample_25_answers(Q9=6)},
        {"answers": _sample_25_answers(Q9=True)},
        {"answers": _sample_25_answers(Q11=["非法笔记方式"])},
        {"answers": _sample_25_answers()[:24] + [{"question_id": "Q1", "value": "本科"}]},
        {"answers": ["not-a-dict"] * 25},
    ]
    for body in bad_cases:
        resp = client.post("/api/v1/account/questionnaire", json=body, headers=h)
        assert resp.status_code == 422 and resp.get_json()["error"]["code"] == "VALIDATION_ERROR"

    # 非法提交绝不落库
    prof = client.get("/api/v1/account/profile", headers=h).get_json()["data"]
    assert prof["questionnaire_version"] == "v0" and prof["completed_at"] is None


def test_otp_cooldown_survives_wrong_attempts_and_login(client, monkeypatch):
    """5 次错码或成功登录都不会重置 60 秒发送冷却，防止绕过限频刷码。"""
    phone = "13100131001"
    t0 = 1_800_000_000.0
    monkeypatch.setattr(service.time, "time", lambda: t0)

    code = _send(client, phone).get_json()["data"]["dev_code"]
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(service.OTP_MAX_ATTEMPTS):
        assert _login(client, phone, wrong).status_code == 400

    # 冷却期内依然 429，不能靠 5 次错码立刻重发
    monkeypatch.setattr(service.time, "time", lambda: t0 + 10.0)
    blocked = _send(client, phone)
    assert blocked.status_code == 429 and blocked.get_json()["error"]["code"] == "OTP_TOO_FREQUENT"

    # 超过 60 秒后恢复可发；成功登录后 60 秒内同样受冷却约束
    monkeypatch.setattr(service.time, "time", lambda: t0 + 61.0)
    code2 = _send(client, phone).get_json()["data"]["dev_code"]
    assert _login(client, phone, code2).status_code == 200
    monkeypatch.setattr(service.time, "time", lambda: t0 + 70.0)
    assert _send(client, phone).status_code == 429


def test_account_security_validation_and_portrait_pii_minimization(app, client):
    """畸形 JSON / 非法头像协议 / 空白昵称 / 超长问卷版本号均返回 422；跨模块画像快照不含 phone。"""
    u = _login_user(client, "13100131002")
    h = auth(u["access_token"])

    bad_json = client.patch("/api/v1/account/me", data="{bad json", content_type="application/json", headers=h)
    assert bad_json.status_code == 422
    non_dict = client.patch("/api/v1/account/me", data="[]", content_type="application/json", headers=h)
    assert non_dict.status_code == 422
    bad_avatar = client.patch("/api/v1/account/me", json={"avatar_url": "javascript:alert(1)"}, headers=h)
    assert bad_avatar.status_code == 422
    blank_nick = client.patch("/api/v1/account/me", json={"nickname": "   "}, headers=h)
    assert blank_nick.status_code == 422

    # 超长或非 vN 格式的问卷版本号不可写入（防 VARCHAR(16) 溢出）
    for bad_ver in ("v999999999999999", "custom", "v0"):
        r = client.post(
            "/api/v1/account/questionnaire",
            json={"answers": _sample_25_answers(), "questionnaire_version": bad_ver},
            headers=h,
        )
        assert r.status_code == 422

    with app.app_context():
        snap = service.get_portrait_snapshot(u["user"]["id"])
        assert "phone" not in snap["user"]
        assert service.ensure_active_user(u["user"]["id"]) == u["user"]["id"]


def test_wechat_login_mock_first_repeat_multi_null_phone_and_downstream(app, client):
    """ACC-02：个人主体微信登录建档/重登/多用户 NULL 手机号共存/下游全链路正常，且 get_user_by_phone(None) 不误命中。"""
    r1 = client.post(
        "/api/v1/account/wechat/login",
        json={"code": "wx-code-alice", "device_id": "wx-dev-a", "platform": "ios"},
        headers=TZ_HEADER,
    )
    assert r1.status_code == 200
    d1 = r1.get_json()["data"]
    assert d1["is_new"] is True
    assert d1["user"]["phone"] == ""
    assert d1["user"]["nickname"].startswith("微信同学")
    assert d1["user"]["last_login_at"].endswith("Z")

    decoded = jwt.decode(d1["access_token"], app.config["SECRET_KEY"], algorithms=["HS256"])
    assert int(decoded["sub"]) == d1["user"]["id"]

    # 同一 code（同一 openid）再次登录 → is_new=False 且不重复建档
    r1_again = client.post(
        "/api/v1/account/wechat/login",
        json={"code": "wx-code-alice", "device_id": "wx-dev-a2", "platform": "android"},
        headers=TZ_HEADER,
    )
    assert r1_again.status_code == 200
    d1_again = r1_again.get_json()["data"]
    assert d1_again["is_new"] is False and d1_again["user"]["id"] == d1["user"]["id"]

    # 第二个微信用户同样无手机号（phone=NULL），不得撞 uk_user_phone 唯一约束
    r2 = client.post(
        "/api/v1/account/wechat/login",
        json={"code": "wx-code-bob"},
        headers=TZ_HEADER,
    )
    assert r2.status_code == 200
    d2 = r2.get_json()["data"]
    assert d2["is_new"] is True and d2["user"]["id"] != d1["user"]["id"] and d2["user"]["phone"] == ""

    # 微信账号可正常使用下游资料/画像/设备/专注接口
    h1 = auth(d1["access_token"])
    assert client.get("/api/v1/account/me", headers=h1).status_code == 200
    assert client.patch("/api/v1/account/me", json={"nickname": "小林同学"}, headers=h1).get_json()["data"]["nickname"] == "小林同学"
    assert len(client.get("/api/v1/account/devices", headers=h1).get_json()["data"]["items"]) == 2
    assert client.post("/api/v1/timer/sessions", json={"mode": "focus", "subject_tag": "数学"}, headers=h1).status_code == 201

    with app.app_context():
        assert db.session.query(UserOAuth).count() == 2
        assert db.session.query(UserAccount).filter(UserAccount.phone.is_(None)).count() == 2
        assert repository.get_user_by_phone(None) is None
        assert repository.get_user_by_phone("") is None


def test_wechat_login_real_jscode2session_unionid_and_upstream_errors(app, client, monkeypatch, caplog):
    """配置 WX_APPID/WX_APPSECRET 时走真实 jscode2session；异常/错误码一律 502 WECHAT_AUTH_FAILED 且不落库、不泄密钥。"""
    import http.client
    import io
    import json as json_mod
    import urllib.error
    import urllib.parse

    secret_val = "super-secret-wx-key-999"
    monkeypatch.setitem(app.config, "WX_APPID", "wx1234567890abcdef")
    monkeypatch.setitem(app.config, "WX_APPSECRET", secret_val)
    monkeypatch.setitem(app.config, "WX_API_BASE_URL", "https://api.weixin.qq.com")

    class _FakeResp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    captured = {}

    def _ok_urlopen(req, timeout=None):
        captured["url"] = req.full_url
        captured["timeout"] = timeout
        return _FakeResp(json_mod.dumps({"openid": "oRealOpenId001", "session_key": "sk1"}).encode("utf-8"))

    monkeypatch.setattr(service.urllib.request, "urlopen", _ok_urlopen)
    r1 = client.post("/api/v1/account/wechat/login", json={"code": "real_code_1"}, headers=TZ_HEADER)
    assert r1.status_code == 200
    d1 = r1.get_json()["data"]
    assert d1["is_new"] is True
    parsed_q = urllib.parse.parse_qs(urllib.parse.urlparse(captured["url"]).query)
    assert parsed_q == {
        "appid": ["wx1234567890abcdef"],
        "secret": [secret_val],
        "js_code": ["real_code_1"],
        "grant_type": ["authorization_code"],
    }

    # 再次登录携带 unionid 时自动补全更新
    monkeypatch.setattr(
        service.urllib.request,
        "urlopen",
        lambda req, timeout=None: _FakeResp(
            json_mod.dumps({"errcode": 0, "openid": "oRealOpenId001", "unionid": "uRealUnion001"}).encode("utf-8")
        ),
    )
    r2 = client.post("/api/v1/account/wechat/login", json={"code": "real_code_2"}, headers=TZ_HEADER)
    assert r2.status_code == 200 and r2.get_json()["data"]["is_new"] is False
    with app.app_context():
        oa = db.session.query(UserOAuth).filter_by(openid="oRealOpenId001").one()
        assert oa.unionid == "uRealUnion001"
        user_cnt_before = db.session.query(UserAccount).count()

    # 微信错误码 / 缺 openid / 非法 JSON / 网络异常均返 502 WECHAT_AUTH_FAILED、不落库、不泄 secret
    failure_stubs = [
        lambda req, timeout=None: _FakeResp(b'{"errcode":40029,"errmsg":"invalid code"}'),
        lambda req, timeout=None: _FakeResp(b'{"errcode":true,"openid":"oBad"}'),
        lambda req, timeout=None: _FakeResp(b'{"session_key":"no_openid"}'),
        lambda req, timeout=None: _FakeResp(b'{"openid":12345}'),
        lambda req, timeout=None: _FakeResp(b"not-json"),
        lambda req, timeout=None: (_ for _ in ()).throw(urllib.error.URLError("dns error")),
        lambda req, timeout=None: (_ for _ in ()).throw(http.client.IncompleteRead(b"cut")),
    ]
    caplog.clear()
    for stub in failure_stubs:
        monkeypatch.setattr(service.urllib.request, "urlopen", stub)
        resp = client.post("/api/v1/account/wechat/login", json={"code": "bad_code"}, headers=TZ_HEADER)
        assert resp.status_code == 502
        assert resp.get_json()["error"]["code"] == "WECHAT_AUTH_FAILED"
        assert secret_val not in resp.get_data(as_text=True)

    assert secret_val not in caplog.text
    with app.app_context():
        assert db.session.query(UserAccount).count() == user_cnt_before


def test_wechat_login_prod_forbids_mock_locked_401_422_and_concurrent_retry(app, client, monkeypatch):
    """非开发环境缺密钥必须 502 严禁 mock；锁定账号 401；畸形入参 422；并发双击撞唯一键回滚无孤儿账号。"""
    from sqlalchemy.exc import IntegrityError

    # 1. 非法入参 422
    for bad in ({}, {"code": "   "}):
        r = client.post("/api/v1/account/wechat/login", json=bad, headers=TZ_HEADER)
        assert r.status_code == 422 and r.get_json()["error"]["code"] == "VALIDATION_ERROR"
    assert client.post("/api/v1/account/wechat/login", data="[]", content_type="application/json", headers=TZ_HEADER).status_code == 422

    # 2. 生产/关闭 mock 且无密钥 → 502 WECHAT_AUTH_FAILED（绝不放行 mock）
    monkeypatch.setitem(app.config, "WX_APPID", "")
    monkeypatch.setitem(app.config, "WX_APPSECRET", "")
    monkeypatch.setitem(app.config, "ALLOW_MOCK_WECHAT_LOGIN", False)
    r_prod = client.post("/api/v1/account/wechat/login", json={"code": "prod-attempt"}, headers=TZ_HEADER)
    assert r_prod.status_code == 502 and r_prod.get_json()["error"]["code"] == "WECHAT_AUTH_FAILED"

    monkeypatch.setitem(app.config, "ALLOW_MOCK_WECHAT_LOGIN", True)
    monkeypatch.setitem(app.config, "TESTING", False)
    monkeypatch.setitem(app.config, "ENV", "production")
    r_prod2 = client.post("/api/v1/account/wechat/login", json={"code": "prod-attempt-2"}, headers=TZ_HEADER)
    assert r_prod2.status_code == 502 and r_prod2.get_json()["error"]["code"] == "WECHAT_AUTH_FAILED"

    # 恢复测试态，验证锁定账号 401
    monkeypatch.setitem(app.config, "TESTING", True)
    ok = client.post("/api/v1/account/wechat/login", json={"code": "lock-me"}, headers=TZ_HEADER).get_json()["data"]
    with app.app_context():
        db.session.get(UserAccount, ok["user"]["id"]).status = "locked"
        db.session.commit()
    r_locked = client.post("/api/v1/account/wechat/login", json={"code": "lock-me"}, headers=TZ_HEADER)
    assert r_locked.status_code == 401 and r_locked.get_json()["error"]["code"] == "UNAUTHORIZED"

    # 3. 并发双击首次登录撞 IntegrityError：回滚未提交的孤儿 user_account 后重查已有绑定
    winner = client.post("/api/v1/account/wechat/login", json={"code": "race-code"}, headers=TZ_HEADER).get_json()["data"]
    with app.app_context():
        before_users = db.session.query(UserAccount).count()

    orig_get_oauth = repository.get_oauth
    calls = {"n": 0}

    def _stale_then_real_get_oauth(provider, openid):
        calls["n"] += 1
        if calls["n"] == 1:
            return None  # 模拟并发前首次查询未看到胜出方提交
        return orig_get_oauth(provider, openid)

    orig_create = repository.create_oauth_user_with_profile

    def _race_create(*args, **kwargs):
        # 模拟先插入了一个未提交 user_account，再在 user_oauth 撞 uk_oauth_provider_openid
        try:
            return orig_create(*args, **kwargs)
        except IntegrityError:
            raise

    monkeypatch.setattr(repository, "get_oauth", _stale_then_real_get_oauth)
    monkeypatch.setattr(repository, "create_oauth_user_with_profile", _race_create)
    r_race = client.post("/api/v1/account/wechat/login", json={"code": "race-code"}, headers=TZ_HEADER)
    assert r_race.status_code == 200
    d_race = r_race.get_json()["data"]
    assert d_race["is_new"] is False and d_race["user"]["id"] == winner["user"]["id"]
    with app.app_context():
        assert db.session.query(UserAccount).count() == before_users


def test_revoke_device_invalidates_token_and_prevents_relogin_resurrection(app, client):
    """ACC-07：设备下线置 revoked_at + token_version 递增；旧 token 立即跨模块 401 且重登永不复活；越权/重复下线 404。"""
    from datetime import datetime, timedelta, timezone

    from app.common.auth import create_token

    # 1. 同一用户在两个设备登录（含手机号登录 + 微信登录校验双入口均写入 did/dv）
    dev1 = _login_user(client, "13900139001", device_id="phone-ios", platform="ios")
    repository.clear_otp_store()
    dev2 = _login_user(client, "13900139001", device_id="ipad-os", platform="ipad")
    other = _login_user(client, "13900139002", device_id="other-phone", platform="android")

    h1 = auth(dev1["access_token"])
    h2 = auth(dev2["access_token"])
    h_other = auth(other["access_token"])

    decoded1 = jwt.decode(dev1["access_token"], app.config["SECRET_KEY"], algorithms=["HS256"])
    decoded2 = jwt.decode(dev2["access_token"], app.config["SECRET_KEY"], algorithms=["HS256"])
    assert decoded1["did"] != decoded2["did"]
    assert decoded1["dv"] == 1 and decoded2["dv"] == 1

    # 微信登录同样签发 did / dv
    wx = client.post(
        "/api/v1/account/wechat/login",
        json={"code": "wx-revoke-test", "device_id": "wx-mini-1", "platform": "mp-weixin"},
        headers=TZ_HEADER,
    ).get_json()["data"]
    wx_decoded = jwt.decode(wx["access_token"], app.config["SECRET_KEY"], algorithms=["HS256"])
    assert wx_decoded["did"] > 0 and wx_decoded["dv"] == 1

    # 2. 跨用户越权下线他人设备 → 404 NOT_FOUND，且不影响他人设备
    r_cross = client.delete(f"/api/v1/account/devices/{decoded2['did']}", headers=h_other)
    assert r_cross.status_code == 404 and r_cross.get_json()["error"]["code"] == "NOT_FOUND"
    assert client.get("/api/v1/account/me", headers=h2).status_code == 200

    # 3. 不存在 / 超大 ID → 404 NOT_FOUND
    assert client.delete("/api/v1/account/devices/999999", headers=h1).status_code == 404
    assert client.delete(f"/api/v1/account/devices/{(1 << 63) + 1}", headers=h1).status_code == 404

    # 4. 设备 1 下线设备 2 → 固定返回 200 {}，设备列表只剩设备 1
    r_del = client.delete(f"/api/v1/account/devices/{decoded2['did']}", headers=h1)
    assert r_del.status_code == 200
    assert r_del.get_json()["data"] == {}

    dev_list = client.get("/api/v1/account/devices", headers=h1).get_json()["data"]["items"]
    assert [d["device_id"] for d in dev_list] == ["phone-ios"]

    # 重复下线同一设备 → 404 NOT_FOUND
    r_del_again = client.delete(f"/api/v1/account/devices/{decoded2['did']}", headers=h1)
    assert r_del_again.status_code == 404 and r_del_again.get_json()["error"]["code"] == "NOT_FOUND"

    # 5. 设备 2 的旧 token 立即全站 401（account + 跨模块 timer），设备 1 照常 200
    for path in ("/api/v1/account/me", "/api/v1/timer/stats"):
        r_revoked = client.get(path, headers=h2)
        assert r_revoked.status_code == 401 and r_revoked.get_json()["error"]["code"] == "UNAUTHORIZED"
    assert client.get("/api/v1/account/me", headers=h1).status_code == 200

    # 6. 关键安全反例：设备 2 重新登录后拿到新 token（dv=2）可用，但下线前泄露的旧 token（dv=1）永久 401 绝不复活！
    repository.clear_otp_store()
    dev2_relogin = _login_user(client, "13900139001", device_id="ipad-os", platform="ipad")
    decoded2_new = jwt.decode(dev2_relogin["access_token"], app.config["SECRET_KEY"], algorithms=["HS256"])
    assert decoded2_new["did"] == decoded2["did"]
    assert decoded2_new["dv"] == 2
    assert client.get("/api/v1/account/me", headers=auth(dev2_relogin["access_token"])).status_code == 200
    r_zombie = client.get("/api/v1/account/me", headers=h2)
    assert r_zombie.status_code == 401 and r_zombie.get_json()["error"]["code"] == "UNAUTHORIZED"

    # 7. 自下线当前设备：本次返回 200 {}，紧接着下一次请求立即 401
    r_self_del = client.delete(f"/api/v1/account/devices/{decoded1['did']}", headers=h1)
    assert r_self_del.status_code == 200 and r_self_del.get_json()["data"] == {}
    assert client.get("/api/v1/account/me", headers=h1).status_code == 401

    # 8. 向后兼容无 did 的存量旧 JWT；伪造非法 did/dv（bool/负数/字符串）一律 401
    with app.app_context():
        legacy_tok = create_token(dev1["user"]["id"])
    assert client.get("/api/v1/account/me", headers=auth(legacy_tok)).status_code == 200

    now = datetime.now(timezone.utc)
    for bad_claims in ({"did": 0}, {"did": -1}, {"did": True}, {"did": "1"}, {"did": decoded2["did"], "dv": 0}, {"dv": "bad"}):
        forged = jwt.encode(
            {"sub": str(dev1["user"]["id"]), "iat": now, "exp": now + timedelta(hours=1), **bad_claims},
            app.config["SECRET_KEY"],
            algorithm="HS256",
        )
        r_bad = client.get("/api/v1/account/me", headers=auth(forged))
        assert r_bad.status_code == 401 and r_bad.get_json()["error"]["code"] == "UNAUTHORIZED"
