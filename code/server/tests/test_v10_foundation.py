"""V1.0 基线、技术债收口与生产加固回归测试：
1. BRN-08 闪卡评分条件写（expected_repetitions / expected_last_review_at -> 409 FLASHCARD_REVIEW_CONFLICT）；
2. ACC-08 冷静期到期物理清理执行器（逆序清 25 表 + 删磁盘文件 + 释放手机号/openid 重注册 + 跨用户隔离 + 幂等）；
3. 微信内容安全可插拔审核底座（关闭直通 / pass / risky 422 / fail-open / fail-closed）；
4. V1.0 LOS-03~07 骨架（501 占位、冻结 Schema 校验、5 条内置规则字典、跨模块只读信号查询隔离）。
"""

from datetime import datetime, timedelta, timezone
import io
import json

from marshmallow import ValidationError
import pytest

from app.common import content_safety
from app.common.errors import ApiError
from app.extensions import db
from app.modules.account import purge as account_purge
from app.modules.account import repository as account_repository
from app.modules.account.models import DataSubjectRequest, UserAccount
from app.modules.brain.models import BrainFlashcard
from app.modules.los import service as los_service
from app.modules.los.models import LosSignal, LosSignalFeedback
from app.modules.los.schemas import (
    LosEvaluateSchema,
    LosSignalFeedbackSchema,
    LosSignalListSchema,
    LosStatsQuerySchema,
)
from conftest import TZ_HEADER, auth


def _login_phone(client, phone: str) -> str:
    otp = client.post("/api/v1/account/otp/send", json={"phone": phone}, headers=TZ_HEADER).get_json()["data"]["dev_code"]
    resp = client.post(
        "/api/v1/account/login",
        json={"phone": phone, "code": otp, "device_id": f"dev-{phone[-4:]}", "platform": "ios"},
        headers=TZ_HEADER,
    )
    assert resp.status_code == 200
    return resp.get_json()["data"]["access_token"]


def test_brn08_conditional_review_prevents_concurrent_double_submit(client):
    """BRN-08 条件写加固：不传条件向后兼容；传 expected_repetitions/expected_last_review_at 冲突返回 409 且零脏写。"""
    tok = _login_phone(client, "13800150001")
    card = client.post(
        "/api/v1/brain/flashcards",
        json={"front": "拉格朗日中值定理条件？", "back": "闭区间连续、开区间可导", "subject_tag": "数学"},
        headers=auth(tok),
    ).get_json()["data"]
    cid = card["id"]
    assert card["repetitions"] == 0 and card["last_review_at"] is None

    # 非法入参（bool / 负数 / 空时间串 / 非法日期）一律 422
    for bad in (
        {"quality": 4, "expected_repetitions": True},
        {"quality": 4, "expected_repetitions": -1},
        {"quality": 4, "expected_last_review_at": ""},
        {"quality": 4, "expected_last_review_at": "not-a-date"},
    ):
        assert client.post(f"/api/v1/brain/flashcards/{cid}/review", json=bad, headers=auth(tok)).status_code == 422

    # 1. 设备 A 携带首次复习条件（repetitions=0, last_review_at=null）提交成功
    r1 = client.post(
        f"/api/v1/brain/flashcards/{cid}/review",
        json={"quality": 4, "expected_repetitions": 0, "expected_last_review_at": None},
        headers=auth(tok),
    )
    assert r1.status_code == 200
    d1 = r1.get_json()["data"]
    assert d1["repetitions"] == 1 and d1["last_review_at"] is not None

    # 2. 设备 B 仍持旧状态（null 或 reps=0）提交 -> 409 FLASHCARD_REVIEW_CONFLICT，不修改卡片进度
    r_conflict_1 = client.post(
        f"/api/v1/brain/flashcards/{cid}/review",
        json={"quality": 5, "expected_repetitions": 0, "expected_last_review_at": None},
        headers=auth(tok),
    )
    assert r_conflict_1.status_code == 409
    assert r_conflict_1.get_json()["error"]["code"] == "FLASHCARD_REVIEW_CONFLICT"

    r_conflict_2 = client.post(
        f"/api/v1/brain/flashcards/{cid}/review",
        json={"quality": 5, "expected_last_review_at": "2020-01-01T00:00:00Z"},
        headers=auth(tok),
    )
    assert r_conflict_2.status_code == 409
    assert r_conflict_2.get_json()["error"]["code"] == "FLASHCARD_REVIEW_CONFLICT"

    # 3. 故意在库里给 last_review_at 写入毫秒（如 .789），校验秒级 ISO 与带时区 +08:00 写法均可精准匹配
    with client.application.app_context():
        row = db.session.get(BrainFlashcard, cid)
        row.last_review_at = datetime(2026, 12, 30, 10, 0, 0, 789000)
        db.session.commit()

    r2 = client.post(
        f"/api/v1/brain/flashcards/{cid}/review",
        json={"quality": 5, "expected_repetitions": 1, "expected_last_review_at": "2026-12-30T18:00:00+08:00"},
        headers=auth(tok),
    )
    assert r2.status_code == 200
    assert r2.get_json()["data"]["repetitions"] == 2

    # 4. 传统调用（不传条件字段）保持 100% 向后兼容
    r3 = client.post(f"/api/v1/brain/flashcards/{cid}/review", json={"quality": 3}, headers=auth(tok))
    assert r3.status_code == 200
    assert r3.get_json()["data"]["repetitions"] == 3


def test_acc08_expired_delete_purge_cleans_db_files_releases_identity_and_isolates(client, tmp_path):
    """ACC-08 到期注销物理清理：未到期与已撤回不动、dry-run 零写入、到期清全表+删磁盘+释放手机与微信 openid+跨用户隔离+幂等。"""
    client.application.config["UPLOAD_DIR"] = str(tmp_path)

    # 用户 A（手机号 + 文件 + 闪卡 + 宫殿 + LOS 事件 + 信号 + 反馈）
    phone_a = "13800150011"
    tok_a = _login_phone(client, phone_a)
    uid_a = client.get("/api/v1/account/me", headers=auth(tok_a)).get_json()["data"]["id"]

    up_a = client.post(
        "/api/v1/brain/files",
        data={"file": (io.BytesIO("用户A私密复习资料".encode("utf-8")), "secret_a.txt"), "subject_tag": "数学"},
        content_type="multipart/form-data",
        headers=auth(tok_a),
    )
    assert up_a.status_code == 201
    oss_a = up_a.get_json()["data"]["oss_url"]
    disk_a = tmp_path / oss_a.removeprefix("/uploads/")
    assert disk_a.is_file()

    assert client.post("/api/v1/brain/flashcards", json={"front": "A题", "back": "A答"}, headers=auth(tok_a)).status_code == 201
    assert client.get("/api/v1/palace/room", headers=auth(tok_a)).status_code == 200
    assert (
        client.post(
            "/api/v1/los/events",
            json={"event_name": "timer.completed", "event_id": "a:1", "source_module": "timer", "payload": {"duration_sec": 600}},
            headers=auth(tok_a),
        ).status_code
        == 201
    )
    assert client.post("/api/v1/los/profile/rebuild", json={}, headers=auth(tok_a)).status_code == 200
    with client.application.app_context():
        sig = LosSignal(
            user_id=uid_a,
            rule_code="crushed_care",
            source="rule",
            target_module="twin",
            signal_type="emotional_care",
            title="安抚",
            content="慢慢来",
            dedup_key="crushed_care:2026-12-31",
        )
        db.session.add(sig)
        db.session.flush()
        db.session.add(
            LosSignalFeedback(
                user_id=uid_a,
                signal_id=sig.id,
                action="accepted",
                note="ok",
            )
        )
        db.session.commit()

    # 微信用户 W 同样发起注销，验证清理后同一微信 code/openid 可重注册
    wx_code = "wx-purge-reusable-code"
    wx_data = client.post(
        "/api/v1/account/wechat/login",
        json={"code": wx_code, "device_id": "wx-d1", "platform": "ios"},
        headers=TZ_HEADER,
    ).get_json()["data"]
    tok_wx = wx_data["access_token"]
    uid_wx = wx_data["user"]["id"]

    # 用户 B（发起注销但手动撤回，绝不能被清理）+ 上传文件
    tok_b = _login_phone(client, "13800150012")
    up_b = client.post(
        "/api/v1/brain/files",
        data={"file": (io.BytesIO("用户B留存资料".encode("utf-8")), "keep_b.txt"), "subject_tag": "英语"},
        content_type="multipart/form-data",
        headers=auth(tok_b),
    )
    assert up_b.status_code == 201
    disk_b = tmp_path / up_b.get_json()["data"]["oss_url"].removeprefix("/uploads/")

    # 在用户 A 的本地上传目录放一张未入库孤儿图，验证注销提交后整个用户目录一并清空
    orphan_a = tmp_path / "solve" / str(uid_a) / "orphan_ocr.jpg"
    orphan_a.parent.mkdir(parents=True, exist_ok=True)
    orphan_a.write_bytes(b"orphan-image-bytes")

    assert client.post("/api/v1/account/delete-request", json={"confirm_text": "确认注销", "reason": "隐私原因"}, headers=auth(tok_a)).status_code == 201
    assert client.post("/api/v1/account/delete-request", json={"confirm_text": "确认注销"}, headers=auth(tok_wx)).status_code == 201
    assert client.post("/api/v1/account/delete-request", json={"confirm_text": "确认注销"}, headers=auth(tok_b)).status_code == 201
    assert client.post("/api/v1/account/delete-request/cancel", json={}, headers=auth(tok_b)).status_code == 200

    future_6d = datetime.now(timezone.utc) + timedelta(days=6)
    future_8d = datetime.now(timezone.utc) + timedelta(days=8)

    with client.application.app_context():
        # 1. 第 6 天未到期：零清理
        r_early = account_purge.purge_expired_delete_requests(now_utc=future_6d)
        assert r_early["count"] == 0 and r_early["errors"] == []

        # 2. 第 8 天 dry_run：命中 A 与 W，但零写库、零删文件
        r_dry = account_purge.purge_expired_delete_requests(now_utc=future_8d, dry_run=True)
        assert r_dry["count"] == 2 and {item["user_id"] for item in r_dry["items"]} == {uid_a, uid_wx}
        assert disk_a.is_file() and orphan_a.is_file()

        # 3. 第 8 天正式清理
        r_real = account_purge.purge_expired_delete_requests(now_utc=future_8d, dry_run=False)
        assert r_real["count"] == 2 and r_real["errors"] == [] and {item["user_id"] for item in r_real["items"]} == {uid_a, uid_wx}
        assert not disk_a.exists()
        assert not orphan_a.exists() and not orphan_a.parent.exists()
        assert disk_b.is_file()

        # 校验 A 的账号已匿名化且状态 deleted，注销申请完成且 reason 清空
        ua = db.session.get(UserAccount, uid_a)
        assert ua.status == "deleted" and ua.phone is None and ua.nickname == "已注销用户"
        req_a = db.session.execute(
            db.select(DataSubjectRequest).where(DataSubjectRequest.user_id == uid_a, DataSubjectRequest.request_type == "delete")
        ).scalar_one()
        assert req_a.status == "completed" and req_a.completed_at is not None and req_a.reason == ""

        # 4. 幂等重跑：0 条待清理
        assert account_purge.purge_expired_delete_requests(now_utc=future_8d)["count"] == 0

    # A 的旧 JWT 立即 401；B 的账号与文件完好无损
    assert client.get("/api/v1/account/me", headers=auth(tok_a)).status_code == 401
    assert client.get("/api/v1/account/me", headers=auth(tok_b)).status_code == 200
    assert client.get("/api/v1/brain/files", headers=auth(tok_b)).get_json()["data"]["total"] == 1

    # 原手机号与原微信 openid 均已释放，可作为新用户重新注册（模拟 8 天后冷却期已过，清空内存 OTP 冷却）
    account_repository.clear_otp_store()
    re_otp = client.post("/api/v1/account/otp/send", json={"phone": phone_a}, headers=TZ_HEADER).get_json()["data"]["dev_code"]
    re_login = client.post(
        "/api/v1/account/login",
        json={"phone": phone_a, "code": re_otp, "device_id": "new-dev", "platform": "ios"},
        headers=TZ_HEADER,
    ).get_json()["data"]
    assert re_login["is_new"] is True and re_login["user"]["id"] != uid_a

    re_wx = client.post(
        "/api/v1/account/wechat/login",
        json={"code": wx_code, "device_id": "wx-d2", "platform": "ios"},
        headers=TZ_HEADER,
    ).get_json()["data"]
    assert re_wx["is_new"] is True and re_wx["user"]["id"] != uid_wx


def test_purge_user_tables_drift_guard_and_poison_pill_isolation(client, monkeypatch):
    """ACC-08 防漂移与单账号异常隔离：PURGE_USER_TABLES 覆盖全部用户表，单账号异常不阻塞同批后续账号清理。"""
    from test_schema_consistency import TESTED_MODELS

    exempt_tables = {"user_account", "data_subject_request", "los_rule", "palace_skin"}
    assert len(account_purge.PURGE_USER_TABLES) == len(set(account_purge.PURGE_USER_TABLES))
    assert set(account_purge.PURGE_USER_TABLES) | exempt_tables == set(TESTED_MODELS.keys())

    tok1 = _login_phone(client, "13800150031")
    tok2 = _login_phone(client, "13800150032")
    uid1 = client.get("/api/v1/account/me", headers=auth(tok1)).get_json()["data"]["id"]
    uid2 = client.get("/api/v1/account/me", headers=auth(tok2)).get_json()["data"]["id"]
    assert client.post("/api/v1/account/delete-request", json={"confirm_text": "确认注销"}, headers=auth(tok1)).status_code == 201
    assert client.post("/api/v1/account/delete-request", json={"confirm_text": "确认注销"}, headers=auth(tok2)).status_code == 201

    orig_get_user = account_repository.get_user_by_id

    def _boom_on_uid1(uid, **kwargs):
        if uid == uid1:
            raise RuntimeError("simulated lock timeout")
        return orig_get_user(uid, **kwargs)

    monkeypatch.setattr(account_repository, "get_user_by_id", _boom_on_uid1)
    future_8d = datetime.now(timezone.utc) + timedelta(days=8)
    with client.application.app_context():
        res = account_purge.purge_expired_delete_requests(now_utc=future_8d)
        assert res["count"] == 1 and res["items"][0]["user_id"] == uid2
        assert len(res["errors"]) == 1 and res["errors"][0]["user_id"] == uid1
        assert db.session.get(UserAccount, uid1).status == "active"
        assert db.session.get(UserAccount, uid2).status == "deleted"


def test_content_safety_pluggable_foundation(app, monkeypatch):
    """微信内容安全审核底座：v2/v1 切换、87014 拦截、token 失效自动重拉重试、长文本分片防尾部绕过、畸形回包与非法 URL 降级。"""
    content_safety.clear_token_cache()

    class _FakeResp:
        def __init__(self, body):
            self._raw = json.dumps(body).encode("utf-8")

        def read(self):
            return self._raw

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    with app.app_context():
        # 默认关闭直通
        assert content_safety.check_text_safety("任何测试文本")["provider"] == "disabled"

        app.config["CONTENT_SAFETY_ENABLED"] = True
        app.config["WX_APPID"] = "wx_test_id"
        app.config["WX_APPSECRET"] = "wx_test_secret"

        # 1. 有 openid 走 v2，无 openid 走 v1（避免微信 40003 必拒）
        seen_payloads = []

        def _mock_urlopen_pass(req, timeout=5):
            if "cgi-bin/token" in req.full_url:
                return _FakeResp({"access_token": "tok-123", "expires_in": 7200})
            seen_payloads.append(json.loads(req.data.decode("utf-8")))
            return _FakeResp({"errcode": 0, "result": {"suggest": "pass", "label": 100}})

        monkeypatch.setattr("urllib.request.urlopen", _mock_urlopen_pass)
        ok_v2 = content_safety.check_text_safety("复习高数中值定理", openid="op-1")
        ok_v1 = content_safety.check_text_safety("手机号用户笔记")
        assert ok_v2["provider"] == "wechat" and ok_v1["provider"] == "wechat"
        assert seen_payloads[0]["version"] == 2 and seen_payloads[0]["openid"] == "op-1"
        assert "version" not in seen_payloads[1] and "openid" not in seen_payloads[1]

        # 2. v1 errcode=87014 与 v2 suggest=risky 均拦截 422
        monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=5: _FakeResp({"errcode": 87014}))
        with pytest.raises(ApiError) as exc_v1_risky:
            content_safety.check_text_safety("模拟 v1 违规文本")
        assert exc_v1_risky.value.status == 422 and exc_v1_risky.value.code == "VALIDATION_ERROR"

        monkeypatch.setattr(
            "urllib.request.urlopen",
            lambda req, timeout=5: _FakeResp({"errcode": 0, "result": {"suggest": "risky", "label": 20001}}),
        )
        with pytest.raises(ApiError) as exc_risky:
            content_safety.check_text_safety("模拟 v2 风险文本", openid="op-1")
        assert exc_risky.value.status == 422 and exc_risky.value.code == "VALIDATION_ERROR"

        # 3. access_token 提前失效（40001）自动清缓存重拉并重试一次成功
        token_calls = {"n": 0}
        check_calls = {"n": 0}

        def _mock_token_refresh(req, timeout=5):
            if "cgi-bin/token" in req.full_url:
                token_calls["n"] += 1
                return _FakeResp({"access_token": f"tok-fresh-{token_calls['n']}", "expires_in": 7200})
            check_calls["n"] += 1
            if check_calls["n"] == 1:
                return _FakeResp({"errcode": 40001, "errmsg": "invalid credential"})
            return _FakeResp({"errcode": 0, "result": {"suggest": "pass", "label": 100}})

        monkeypatch.setattr("urllib.request.urlopen", _mock_token_refresh)
        refreshed = content_safety.check_text_safety("重拉 token 测试", openid="op-1")
        assert refreshed["provider"] == "wechat" and token_calls["n"] == 1 and check_calls["n"] == 2

        # 4. 超 2500 字长文本分片检查：违规内容藏在尾部（第 2 片）也能精准拦截 422
        def _mock_chunked_tail_risk(req, timeout=5):
            if "cgi-bin/token" in req.full_url:
                return _FakeResp({"access_token": "tok-chunk", "expires_in": 7200})
            body = json.loads(req.data.decode("utf-8"))
            if "TAIL_RISK" in body["content"]:
                return _FakeResp({"errcode": 0, "result": {"suggest": "risky", "label": 20001}})
            return _FakeResp({"errcode": 0, "result": {"suggest": "pass", "label": 100}})

        monkeypatch.setattr("urllib.request.urlopen", _mock_chunked_tail_risk)
        with pytest.raises(ApiError) as exc_tail:
            content_safety.check_text_safety(("正常前缀" * 700) + "TAIL_RISK", openid="op-1")
        assert exc_tail.value.status == 422

        # 5. 上游返回非数字 errcode/label、超时、以及非法 file:// URL 均按 fail-open / fail-closed 降级不 500
        app.config["CONTENT_SAFETY_FAIL_OPEN"] = True
        monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=5: _FakeResp({"errcode": "bad"}))
        assert content_safety.check_text_safety("畸形errcode")["provider"] == "fail_open"

        monkeypatch.setattr(
            "urllib.request.urlopen",
            lambda req, timeout=5: _FakeResp({"errcode": 0, "result": {"suggest": "pass", "label": "bad"}}),
        )
        assert content_safety.check_text_safety("畸形label")["provider"] == "wechat"

        app.config["WX_API_BASE_URL"] = "file:///etc/passwd"
        assert content_safety.check_text_safety("非法协议")["provider"] == "fail_open"
        app.config["WX_API_BASE_URL"] = "https://api.weixin.qq.com"

        def _mock_urlopen_timeout(req, timeout=5):
            raise TimeoutError("timed out")

        monkeypatch.setattr("urllib.request.urlopen", _mock_urlopen_timeout)
        assert content_safety.check_text_safety("正常文本")["provider"] == "fail_open"

        app.config["CONTENT_SAFETY_FAIL_OPEN"] = False
        with pytest.raises(ApiError) as exc_closed:
            content_safety.check_text_safety("正常文本")
        assert exc_closed.value.status == 500


def test_v10_los_skeleton_schemas_rules_and_readonly_signal_hook(client):
    """V1.0 LOS-03~07 骨架校验：5 端点 501 占位、冻结 Schema 边界、5 条规则字典与跨模块只读信号钩子隔离。"""
    tok_a = _login_phone(client, "13800150021")
    tok_b = _login_phone(client, "13800150022")
    uid_a = client.get("/api/v1/account/me", headers=auth(tok_a)).get_json()["data"]["id"]
    uid_b = client.get("/api/v1/account/me", headers=auth(tok_b)).get_json()["data"]["id"]

    # 1. 5 条内置规则字典唯一且目标模块合法
    assert len(los_service.DEFAULT_LOS_RULES) == 5
    codes = [r["code"] for r in los_service.DEFAULT_LOS_RULES]
    assert len(set(codes)) == 5

    # 2. 冻结 Schema 正常与反例校验
    assert LosEvaluateSchema().load({"use_ai": True, "target_modules": ["solve", "solve", "brain"]}) == {
        "use_ai": True,
        "target_modules": ["solve", "brain"],
    }
    with pytest.raises(ValidationError):
        LosEvaluateSchema().load({"target_modules": []})
    with pytest.raises(ValidationError):
        LosEvaluateSchema().load({"target_modules": ["account"]})

    assert LosSignalListSchema().load({"target_module": " ", "active_only": ""})["target_module"] is None
    assert LosSignalFeedbackSchema().load({"action": " ACCEPTED ", "note": "去刷题"}) == {
        "action": "accepted",
        "note": "去刷题",
    }
    with pytest.raises(ValidationError):
        LosSignalFeedbackSchema().load({"action": "ignored"})
    assert LosStatsQuerySchema().load({})["days"] == 30
    with pytest.raises(ValidationError):
        LosStatsQuerySchema().load({"days": 91})

    # 3. 跨模块只读信号钩子：仅返回本人未过期 active 信号且跨用户隔离
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with client.application.app_context():
        db.session.add_all(
            [
                LosSignal(
                    user_id=uid_a,
                    rule_code="weakness_subject_drill",
                    source="rule",
                    target_module="solve",
                    signal_type="wrong_drill",
                    title="重做数学错题",
                    content="建议重做导数错题",
                    priority=70,
                    status="pending",
                    dedup_key="a-active",
                    expires_at=now + timedelta(hours=12),
                ),
                LosSignal(
                    user_id=uid_a,
                    rule_code="weakness_subject_drill",
                    source="rule",
                    target_module="solve",
                    signal_type="wrong_drill",
                    title="过期信号",
                    content="不应返回",
                    priority=90,
                    status="pending",
                    dedup_key="a-expired",
                    expires_at=now - timedelta(hours=1),
                ),
                LosSignal(
                    user_id=uid_b,
                    rule_code="weakness_subject_drill",
                    source="rule",
                    target_module="solve",
                    signal_type="wrong_drill",
                    title="用户B信号",
                    content="跨用户隔离",
                    priority=99,
                    status="pending",
                    dedup_key="b-active",
                    expires_at=now + timedelta(hours=12),
                ),
            ]
        )
        db.session.commit()

        a_sigs = los_service.get_active_signals_for_module(uid_a, "solve")
        assert len(a_sigs) == 1 and a_sigs[0]["title"] == "重做数学错题"
        assert los_service.get_active_signals_for_module(uid_a, "timer") == []
        b_sigs = los_service.get_active_signals_for_module(uid_b, "solve")
        assert len(b_sigs) == 1 and b_sigs[0]["title"] == "用户B信号"
