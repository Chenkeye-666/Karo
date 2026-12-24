"""W3 公共底座测试：微信 PATCH 转发中间件、NDJSON 流式层、轻量 AI 客户端与额度防刷。"""

import io
import json
import urllib.error

import pytest

from app.common import ai_client
from app.common.errors import ApiError
from app.common.streaming import (
    NDJSON_MIMETYPE,
    STREAM_INTERRUPTED_CODE,
    ndjson_delta,
    ndjson_done,
    stream_ndjson,
)
from app.modules.account import repository as acc_repo
from conftest import TZ_HEADER, auth


@pytest.fixture(autouse=True)
def _reset_stores():
    ai_client.clear_quota_store()
    acc_repo.clear_otp_store()
    yield
    ai_client.clear_quota_store()
    acc_repo.clear_otp_store()


def _login_token(client, phone="13800138888"):
    code = client.post("/api/v1/account/otp/send", json={"phone": phone}, headers=TZ_HEADER).get_json()["data"]["dev_code"]
    return client.post("/api/v1/account/login", json={"phone": phone, "code": code}, headers=TZ_HEADER).get_json()["data"]["access_token"]


def test_wechat_patch_override_account_me(client):
    """白名单内 POST + X-HTTP-Method-Override: PATCH 等同原生 PATCH /account/me。"""
    tok = _login_token(client, "13800138801")
    headers = {**auth(tok), "X-HTTP-Method-Override": "PATCH"}
    resp = client.post("/api/v1/account/me", json={"nickname": "微信改名"}, headers=headers)
    assert resp.status_code == 200
    assert resp.get_json()["data"]["nickname"] == "微信改名"

    # 原生 PATCH 照常生效
    resp2 = client.patch("/api/v1/account/me", json={"nickname": "原生改名"}, headers=auth(tok))
    assert resp2.status_code == 200
    assert resp2.get_json()["data"]["nickname"] == "原生改名"


def test_wechat_patch_override_timer_session(client):
    """白名单内 POST /timer/sessions/{id} + X-HTTP-Method-Override: PATCH 可暂停计时。"""
    tok = _login_token(client, "13800138802")
    created = client.post("/api/v1/timer/sessions", json={"mode": "focus"}, headers=auth(tok))
    assert created.status_code == 201
    sid = created.get_json()["data"]["session"]["id"]

    paused = client.post(
        f"/api/v1/timer/sessions/{sid}",
        json={"action": "pause"},
        headers={**auth(tok), "X-HTTP-Method-Override": "PATCH"},
    )
    assert paused.status_code == 200
    assert paused.get_json()["data"]["session"]["status"] == "paused"


def test_wechat_patch_override_ignores_non_whitelist_path(client):
    """非白名单路径带 X-HTTP-Method-Override: PATCH 不应被改写为 PATCH。"""
    headers = {**TZ_HEADER, "X-HTTP-Method-Override": "PATCH"}
    resp = client.post("/api/v1/account/otp/send", json={"phone": "13800138803"}, headers=headers)
    assert resp.status_code == 200
    assert resp.get_json()["data"]["expires_in"] == 300


def test_stream_ndjson_success_headers_utf8_and_single_done(app):
    """正常 NDJSON 流：响应头合规、中文 UTF-8 原样输出、done 后不发额外数据。"""

    @app.post("/api/v1/_test/ndjson-ok")
    def _route():
        def events():
            yield ndjson_delta("先圈出负号，")
            yield ndjson_delta("移项后再核对。")
            yield ndjson_done({"session_id": 312})
            yield ndjson_delta("不应发出的尾部数据")

        return stream_ndjson(events())

    resp = app.test_client().post("/api/v1/_test/ndjson-ok", headers=TZ_HEADER)
    assert resp.status_code == 200
    assert resp.headers["Content-Type"] == NDJSON_MIMETYPE
    assert resp.headers["Cache-Control"] == "no-cache"
    assert resp.headers["X-Accel-Buffering"] == "no"

    raw = resp.get_data(as_text=True)
    assert "先圈出负号，" in raw
    lines = [json.loads(line) for line in raw.splitlines() if line.strip()]
    assert lines == [
        {"type": "delta", "text": "先圈出负号，"},
        {"type": "delta", "text": "移项后再核对。"},
        {"type": "done", "data": {"session_id": 312}},
    ]


def test_stream_ndjson_error_before_first_line_returns_http_error(app):
    """首行发出前抛 ApiError：返回标准 HTTP 错误 JSON，而非 HTTP 200 流。"""

    @app.post("/api/v1/_test/ndjson-preflight-err")
    def _route():
        def events():
            raise ApiError("AI_QUOTA_EXCEEDED", "今日额度已用完", 429)
            yield ndjson_done({})  # pragma: no cover

        return stream_ndjson(events())

    resp = app.test_client().post("/api/v1/_test/ndjson-preflight-err", headers=TZ_HEADER)
    assert resp.status_code == 429
    body = resp.get_json()
    assert body["error"]["code"] == "AI_QUOTA_EXCEEDED"
    assert "meta" in body


def test_stream_ndjson_error_mid_stream_emits_interrupted_without_done(app):
    """流开始后中途异常：输出单行 STREAM_INTERRUPTED 错误帧并关闭，绝不补发 done。"""

    @app.post("/api/v1/_test/ndjson-mid-err")
    def _route():
        def events():
            yield ndjson_delta("第一步")
            raise RuntimeError("upstream reset")

        return stream_ndjson(events())

    resp = app.test_client().post("/api/v1/_test/ndjson-mid-err", headers=TZ_HEADER)
    assert resp.status_code == 200
    lines = [json.loads(line) for line in resp.get_data(as_text=True).splitlines() if line.strip()]
    assert lines == [
        {"type": "delta", "text": "第一步"},
        {"error": {"code": STREAM_INTERRUPTED_CODE, "message": "生成中断，请重试"}},
    ]


def test_ai_client_mock_stream_and_daily_quota(app, monkeypatch):
    """无 LLM_API_KEY 自动降级多片 mock 流，且单用户每日额度超限立即抛 429。"""
    monkeypatch.setitem(app.config, "LLM_API_KEY", "")
    monkeypatch.setitem(app.config, "AI_DAILY_QUOTA_PER_USER", 2)

    with app.app_context():
        chunks = list(
            ai_client.stream_chat(
                [{"role": "user", "content": "帮我拆题"}],
                user_id=101,
                mock_reply="第一步审题，第二步列式，第三步验算。",
                chunk_size=6,
            )
        )
        assert len(chunks) >= 2
        assert "".join(chunks) == "第一步审题，第二步列式，第三步验算。"

        full = ai_client.complete_chat(
            [{"role": "user", "content": "再来一次"}],
            user_id=101,
            mock_reply=lambda: "第二次调用成功",
        )
        assert full == "第二次调用成功"

        # 第 3 次超额：调用 stream_chat 时立即抛 429，不等迭代
        with pytest.raises(ApiError) as exc_info:
            ai_client.stream_chat([{"role": "user", "content": "超额"}], user_id=101)
        assert exc_info.value.status == 429
        assert exc_info.value.code == "AI_QUOTA_EXCEEDED"

        # 其他用户额度独立
        other = ai_client.complete_chat([{"role": "user", "content": "用户 2"}], user_id=102, mock_reply="OK")
        assert other == "OK"


def test_ai_client_openai_sse_stream_and_error(app, monkeypatch):
    """配置 LLM_API_KEY 时正确解析 OpenAI SSE 增量并在上游异常时转 AIClientError。"""
    monkeypatch.setitem(app.config, "LLM_API_KEY", "sk-test-key")
    monkeypatch.setitem(app.config, "LLM_BASE_URL", "https://example.invalid/v1")

    sse_payload = (
        'data: {"choices":[{"delta":{"role":"assistant"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"两边同时减 3，"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"得 x = 2。"}}]}\n\n'
        "data: [DONE]\n\n"
    ).encode("utf-8")

    class _FakeResp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    captured = {}

    def _fake_urlopen(req, timeout=None):
        captured["url"] = req.full_url
        captured["auth"] = req.get_header("Authorization")
        captured["body"] = json.loads(req.data.decode("utf-8"))
        return _FakeResp(sse_payload)

    monkeypatch.setattr(ai_client.urllib.request, "urlopen", _fake_urlopen)

    with app.app_context():
        chunks = list(ai_client.stream_chat([{"role": "user", "content": "解方程"}], model="deepseek-chat"))
    assert chunks == ["两边同时减 3，", "得 x = 2。"]
    assert captured["url"] == "https://example.invalid/v1/chat/completions"
    assert captured["auth"] == "Bearer sk-test-key"
    assert captured["body"]["stream"] is True

    def _boom(req, timeout=None):
        raise urllib.error.URLError("connection timed out")

    monkeypatch.setattr(ai_client.urllib.request, "urlopen", _boom)
    with app.app_context():
        with pytest.raises(ai_client.AIClientError) as exc_info:
            list(ai_client.stream_chat([{"role": "user", "content": "超时"}]))
    assert exc_info.value.code == STREAM_INTERRUPTED_CODE
    assert exc_info.value.status == 502


def test_non_dev_envs_require_non_default_secret_key_and_honor_create_all(monkeypatch):
    """prod / PRODUCTION / staging 等全部非开发环境禁止默认 SECRET_KEY，并响应 CREATE_ALL 覆盖。"""
    from app import create_app
    from app.config import Config, DEV_SECRET_KEY

    for env_val in ("production", "PRODUCTION", "prod", "staging"):
        class NonDevConfig(Config):
            ENV = env_val
            SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"

        monkeypatch.delenv("SECRET_KEY", raising=False)
        with pytest.raises(RuntimeError):
            create_app(NonDevConfig)

        monkeypatch.setenv("SECRET_KEY", DEV_SECRET_KEY)
        with pytest.raises(RuntimeError):
            create_app(NonDevConfig)

        monkeypatch.setenv("SECRET_KEY", "x" * 32)
        monkeypatch.setenv("CREATE_ALL", "0")
        built = create_app(NonDevConfig)
        assert built.config["SECRET_KEY"] == "x" * 32
        assert built.config["CREATE_ALL"] is False
        assert built.config["ALLOW_DEV_OTP"] is False
        assert built.config["ALLOW_MOCK_WECHAT_LOGIN"] is False


def test_nested_validation_error_and_request_too_large_envelope(app):
    """嵌套 Marshmallow ValidationError 不再 500 TypeError；超大请求体返回 413 FILE_TOO_LARGE。"""
    from app.modules.brain.schemas import NoteUpdateSchema

    @app.post("/api/v1/_test/nested-validate")
    def _nested():
        NoteUpdateSchema().load({"tags": [123]})
        return {"ok": True}  # pragma: no cover

    resp = app.test_client().post("/api/v1/_test/nested-validate", headers=TZ_HEADER)
    assert resp.status_code == 422
    assert resp.get_json()["error"]["code"] == "VALIDATION_ERROR"

    app.config["MAX_CONTENT_LENGTH"] = 64
    big = app.test_client().post(
        "/api/v1/account/otp/send",
        data="{" + "a" * 200 + "}",
        content_type="application/json",
        headers=TZ_HEADER,
    )
    assert big.status_code == 413
    assert big.get_json()["error"]["code"] == "FILE_TOO_LARGE"


def test_ai_quota_cannot_be_bypassed_by_switching_client_timezone(app, monkeypatch):
    """切换 X-Client-Timezone（东十四区 / 西十二区）不可绕过 AI 每日额度。"""
    from zoneinfo import ZoneInfo

    monkeypatch.setitem(app.config, "LLM_API_KEY", "")
    monkeypatch.setitem(app.config, "AI_DAILY_QUOTA_PER_USER", 1)

    with app.app_context():
        ai_client.complete_chat(
            [{"role": "user", "content": "第1次"}],
            user_id=202,
            client_tz=ZoneInfo("Pacific/Kiritimati"),
            mock_reply="OK",
        )
        with pytest.raises(ApiError) as exc_info:
            ai_client.complete_chat(
                [{"role": "user", "content": "切时区绕过"}],
                user_id=202,
                client_tz=ZoneInfo("Etc/GMT+12"),
                mock_reply="NO",
            )
    assert exc_info.value.status == 429
    assert exc_info.value.code == "AI_QUOTA_EXCEEDED"


def test_ai_client_incomplete_read_invalid_scheme_and_iso_utc_aware(app, monkeypatch):
    """http.client.IncompleteRead 与非法 LLM_BASE_URL 均转为 AIClientError；iso_utc 兼容 aware datetime。"""
    from datetime import datetime, timedelta, timezone
    import http.client

    from app.common import storage
    from app.common.response import iso_utc

    dt_plus8 = datetime(2026, 12, 13, 12, 0, 0, tzinfo=timezone(timedelta(hours=8)))
    assert iso_utc(dt_plus8) == "2026-12-13T04:00:00Z"

    monkeypatch.setitem(app.config, "LLM_API_KEY", "sk-test-key")
    monkeypatch.setitem(app.config, "LLM_BASE_URL", "file:///etc/passwd")
    with app.app_context():
        with pytest.raises(ai_client.AIClientError):
            list(ai_client.stream_chat([{"role": "user", "content": "bad url"}]))

    monkeypatch.setitem(app.config, "LLM_BASE_URL", "https://example.invalid/v1")

    def _incomplete(req, timeout=None):
        raise http.client.IncompleteRead(b"partial")

    monkeypatch.setattr(ai_client.urllib.request, "urlopen", _incomplete)
    with app.app_context():
        with pytest.raises(ai_client.AIClientError) as exc_info:
            list(ai_client.stream_chat([{"role": "user", "content": "cut"}]))
        assert exc_info.value.status == 502 and exc_info.value.code == STREAM_INTERRUPTED_CODE

        # storage 路径穿越防御
        with pytest.raises(FileNotFoundError):
            storage.read_stored_bytes("/uploads/../../etc/passwd")


def test_unified_subject_dictionary_write_and_filter_boundaries():
    """公共 9 科字典边界：写侧降级「未分类」+「高数」→「数学」；查侧空串不筛、未知值绝不降级「未分类」。"""
    from app.common.subjects import (
        DEFAULT_SUBJECT_TAG,
        STANDARD_SUBJECTS,
        normalize_subject_filter,
        normalize_subject_tag,
    )

    assert STANDARD_SUBJECTS == ("未分类", "数学", "英语", "政治", "专业课", "物理", "化学", "编程", "其他")
    for s in STANDARD_SUBJECTS:
        assert normalize_subject_tag(s) == s
        assert normalize_subject_tag(f"  {s}  ") == s
        assert normalize_subject_filter(f" {s} ") == s

    # 历史别名「高数」在写/查两侧统一映射「数学」
    assert normalize_subject_tag("高数") == "数学"
    assert normalize_subject_tag("  高数 ") == "数学"
    assert normalize_subject_filter("高数") == "数学"
    assert normalize_subject_filter(" 高数 ") == "数学"

    # 写侧空值/非法值静默降级「未分类」
    for raw in (None, "", "   ", 123, "火星文", "线性代数"):
        assert normalize_subject_tag(raw) == DEFAULT_SUBJECT_TAG

    # 查侧空值返回 None（不筛），未知值原样透传绝不降级为「未分类」
    for raw in (None, "", "   ", 123):
        assert normalize_subject_filter(raw) is None
    assert normalize_subject_filter("火星文") == "火星文"
    assert normalize_subject_filter("  线性代数 ") == "线性代数"


def test_v02_predeclared_schemas_boundaries():
    """V0.2 预声明 Schema 边界：WechatLoginSchema 空白清洗、NoteUpdateSchema.version INT32 上界。"""
    from marshmallow import ValidationError

    from app.modules.account.schemas import WechatLoginSchema
    from app.modules.brain.schemas import MAX_INT32, NoteUpdateSchema

    with pytest.raises(ValidationError):
        WechatLoginSchema().load({"code": "   "})

    loaded = WechatLoginSchema().load({"code": "  wx_code_1 ", "phone_code": "  ", "device_id": "", "platform": " ios "})
    assert loaded == {"code": "wx_code_1", "phone_code": None, "device_id": None, "platform": "ios"}

    assert NoteUpdateSchema().load({"title": "笔记标题", "version": MAX_INT32})["version"] == MAX_INT32
    with pytest.raises(ValidationError):
        NoteUpdateSchema().load({"title": "笔记标题", "version": MAX_INT32 + 1})
    with pytest.raises(ValidationError):
        NoteUpdateSchema().load({"version": 1})


def test_ai_quota_persists_in_db_and_isolates_llm_and_ocr_scopes(app, monkeypatch):
    """ai_daily_quota 真落库持久化：llm/ocr 双桶独立互不挤占、过 7 天旧记录惰性清理、非法 scope 报错。"""
    from sqlalchemy import text

    from app.extensions import db

    monkeypatch.setitem(app.config, "AI_DAILY_QUOTA_PER_USER", 2)
    monkeypatch.setitem(app.config, "OCR_DAILY_QUOTA_PER_USER", 1)

    with app.app_context():
        # 预置一条 15 天前过期记录验证惰性清理
        with db.engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO ai_daily_quota (user_id, quota_date, scope, used_count, updated_at) "
                    "VALUES (999, '2020-01-01', 'llm', 5, '2020-01-01 00:00:00.000')"
                )
            )
        ai_client._LAST_PRUNED_DAY = ""

        assert ai_client.check_and_consume_quota(301, scope="llm") == 1
        assert ai_client.check_and_consume_quota(301, scope="llm") == 2
        with pytest.raises(ApiError) as exc_llm:
            ai_client.check_and_consume_quota(301, scope="llm")
        assert exc_llm.value.status == 429 and exc_llm.value.code == "AI_QUOTA_EXCEEDED"

        # ocr 桶完全独立，llm 满额后 ocr 依然可用且只受 OCR_DAILY_QUOTA_PER_USER 控制
        assert ai_client.check_and_consume_quota(301, scope="ocr") == 1
        with pytest.raises(ApiError) as exc_ocr:
            ai_client.check_and_consume_quota(301, scope="ocr")
        assert exc_ocr.value.status == 429 and exc_ocr.value.code == "AI_QUOTA_EXCEEDED"

        # 校验数据库真实落盘且过期记录已自动淘汰
        with db.engine.connect() as conn:
            rows = conn.execute(
                text("SELECT user_id, scope, used_count FROM ai_daily_quota ORDER BY scope")
            ).fetchall()
        assert rows == [(301, "llm", 2), (301, "ocr", 1)]

        with pytest.raises(ValueError):
            ai_client.check_and_consume_quota(301, scope="unknown")


def test_vision_extract_validation_mock_openai_and_zero_secret_leak(app, client, monkeypatch, caplog):
    """vision_extract：先校验再扣 ocr 桶、支持 mock/OpenAI 多模态 str+list 响应、零泄密、兼容活跃只读 session。"""
    import base64
    import logging

    from app.modules.account import service as account_service

    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    jpeg_bytes = b"\xff\xd8\xff\xe0" + b"\x11" * 32

    monkeypatch.setitem(app.config, "LLM_API_KEY", "")
    monkeypatch.setitem(app.config, "VISION_API_KEY", "")
    monkeypatch.setitem(app.config, "AI_DAILY_QUOTA_PER_USER", 1)
    monkeypatch.setitem(app.config, "OCR_DAILY_QUOTA_PER_USER", 2)

    with app.app_context():
        # 1. 非法入参在扣配额前拦截，绝不白扣用户 ocr 额度
        for bad_kwargs, expected_status in (
            ({"image_bytes": b"", "mime_type": "image/png", "prompt": "识图"}, 422),
            ({"image_bytes": png_bytes, "mime_type": "image/gif", "prompt": "识图"}, 422),
            ({"image_bytes": b"not-a-png", "mime_type": "image/png", "prompt": "识图"}, 422),
            ({"image_bytes": png_bytes, "mime_type": "image/jpeg", "prompt": "识图"}, 422),
            ({"image_bytes": png_bytes, "mime_type": "image/png", "prompt": "   "}, 422),
            ({"image_bytes": png_bytes, "mime_type": "image/png", "prompt": "识图", "detail": "ultra"}, 422),
        ):
            with pytest.raises(ApiError) as exc_info:
                ai_client.vision_extract(user_id=401, **bad_kwargs)
            assert exc_info.value.status == expected_status

        monkeypatch.setitem(app.config, "VISION_MAX_IMAGE_BYTES", 16)
        with pytest.raises(ApiError) as exc_big:
            ai_client.vision_extract(png_bytes, mime_type="image/png", prompt="识图", user_id=401)
        assert exc_big.value.status == 413 and exc_big.value.code == "FILE_TOO_LARGE"
        monkeypatch.setitem(app.config, "VISION_MAX_IMAGE_BYTES", 10 * 1024 * 1024)

        # 2. 无 Key 走 mock 降级，只扣 ocr 桶（2 次），不挤占 llm 桶
        r1 = ai_client.vision_extract(png_bytes, mime_type="image/png", prompt="提取题干", user_id=401, mock_reply="2x+3=7")
        assert r1 == "2x+3=7"
        assert ai_client.complete_chat([{"role": "user", "content": "hi"}], user_id=401, mock_reply="hello") == "hello"

        # 3. 真实用户 ensure_active_user 开启只读 db.session 后立刻调 vision_extract（验证 SQLite StaticPool 无冲突）
        tok = _login_token(client, "13800138809")
        me_uid = client.get("/api/v1/account/me", headers=auth(tok)).get_json()["data"]["id"]
        assert account_service.ensure_active_user(me_uid) == me_uid
        r_after_read = ai_client.vision_extract(
            jpeg_bytes, mime_type="image/jpg", prompt="识别公式", user_id=me_uid, mock_reply=lambda: "x^2 + 1 = 0"
        )
        assert r_after_read == "x^2 + 1 = 0"

        # 4. 配置 VISION_* 时发送标准 OpenAI 多模态 data URI 请求并兼容 str / list content 响应
        monkeypatch.setitem(app.config, "VISION_API_KEY", "sk-vision-super-secret")
        monkeypatch.setitem(app.config, "VISION_BASE_URL", "https://vision.example.invalid/v1")
        monkeypatch.setitem(app.config, "VISION_MODEL", "gpt-4o-mini")

        class _FakeResp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        captured = {}
        responses = [
            json.dumps({"choices": [{"message": {"content": "【识别题干】\n求极限 lim x->0 sin(x)/x"}}]}).encode("utf-8"),
            json.dumps(
                {"choices": [{"message": {"content": [{"type": "text", "text": "分段1"}, {"type": "text", "text": "分段2"}]}}]}
            ).encode("utf-8"),
        ]

        def _fake_urlopen(req, timeout=None):
            captured["url"] = req.full_url
            captured["auth"] = req.get_header("Authorization")
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return _FakeResp(responses.pop(0))

        monkeypatch.setattr(ai_client.urllib.request, "urlopen", _fake_urlopen)

        out1 = ai_client.vision_extract(
            png_bytes, mime_type="image/png", prompt="请识别题目", system_prompt="严格按格式", user_id=401
        )
        assert "sin(x)/x" in out1
        assert captured["url"] == "https://vision.example.invalid/v1/chat/completions"
        assert captured["auth"] == "Bearer sk-vision-super-secret"
        assert captured["body"]["model"] == "gpt-4o-mini"
        assert captured["body"]["stream"] is False
        expected_uri = "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")
        assert captured["body"]["messages"][0]["role"] == "system"
        assert captured["body"]["messages"][1]["content"][1]["image_url"]["url"] == expected_uri

        # 第 3 次超 ocr 配额（2 次上限）→ 429
        with pytest.raises(ApiError) as exc_quota:
            ai_client.vision_extract(png_bytes, mime_type="image/png", prompt="超额", user_id=401)
        assert exc_quota.value.status == 429 and exc_quota.value.code == "AI_QUOTA_EXCEEDED"

        # 兼容 list content 返回
        out2 = ai_client.vision_extract(jpeg_bytes, mime_type="image/jpeg", prompt="识别讲义")
        assert out2 == "分段1分段2"

        # 5. 仅配纯文本 LLM_API_KEY（未配 VISION_API_KEY / VISION_MODEL）时安全降级 mock，绝不向纯文本模型发图报 400
        monkeypatch.setitem(app.config, "VISION_API_KEY", "")
        monkeypatch.setitem(app.config, "VISION_MODEL", "")
        monkeypatch.setitem(app.config, "LLM_API_KEY", "sk-text-only-deepseek")
        monkeypatch.setitem(app.config, "LLM_MODEL", "deepseek-flash")

        def _must_not_call(*args, **kwargs):
            raise AssertionError("text-only LLM config must not trigger vision HTTP call")

        monkeypatch.setattr(ai_client.urllib.request, "urlopen", _must_not_call)
        assert (
            ai_client.vision_extract(png_bytes, mime_type="image/png", prompt="识图", mock_reply="text-only-safe-mock")
            == "text-only-safe-mock"
        )

        # 显式指定 VISION_MODEL 时（同 Key 多模型中转站）可复用 LLM_API_KEY 发真实多模态请求
        monkeypatch.setitem(app.config, "VISION_MODEL", "qwen-vl-max")
        responses.append(json.dumps({"choices": [{"message": {"content": "同Key视觉成功"}}]}).encode("utf-8"))
        monkeypatch.setattr(ai_client.urllib.request, "urlopen", _fake_urlopen)
        assert ai_client.vision_extract(png_bytes, mime_type="image/png", prompt="识图") == "同Key视觉成功"
        assert captured["auth"] == "Bearer sk-text-only-deepseek" and captured["body"]["model"] == "qwen-vl-max"

        # 6. 上游异常抛 AIClientError(502) 且日志绝不泄漏 api_key 或 base64 原文
        monkeypatch.setitem(app.config, "VISION_API_KEY", "sk-vision-super-secret")
        def _boom(req, timeout=None):
            raise urllib.error.URLError("secret-free network timeout")

        monkeypatch.setattr(ai_client.urllib.request, "urlopen", _boom)
        with caplog.at_level(logging.WARNING):
            with pytest.raises(ai_client.AIClientError) as exc_err:
                ai_client.vision_extract(png_bytes, mime_type="image/png", prompt="超时")
        assert exc_err.value.status == 502
        assert "sk-vision-super-secret" not in caplog.text
        assert "base64," not in caplog.text


def test_testing_config_isolates_vision_model(app, monkeypatch):
    """TestingConfig 必须显式置空 VISION_MODEL，防止宿主机环境变量污染 mock OCR 回归用例。"""
    from app.modules.solve import settings as solve_settings

    monkeypatch.setenv("VISION_MODEL", "deepseek-flash")
    monkeypatch.delenv("OCR_PROVIDER", raising=False)
    with app.app_context():
        assert app.config.get("VISION_MODEL") == ""
        assert app.config.get("VISION_API_KEY") == ""
        assert solve_settings.ocr_provider() == "mock"
