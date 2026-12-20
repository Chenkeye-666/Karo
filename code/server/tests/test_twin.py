"""twin 模块全量测试：TWN-01/02/03/05/07/08、NDJSON 流式、断流回滚、分页与跨用户隔离。"""

import json

import pytest

from app.common import ai_client
from app.common.streaming import NDJSON_MIMETYPE, STREAM_INTERRUPTED_CODE
from app.extensions import db
from app.modules.account import repository as acc_repo
from app.modules.account.models import UserAccount
from app.modules.twin.models import TwinMessage, TwinProfile
from conftest import TZ_HEADER, auth


@pytest.fixture(autouse=True)
def _reset_stores():
    acc_repo.clear_otp_store()
    ai_client.clear_quota_store()
    yield
    acc_repo.clear_otp_store()
    ai_client.clear_quota_store()


def _login_user(client, phone):
    code = client.post("/api/v1/account/otp/send", json={"phone": phone}, headers=TZ_HEADER).get_json()["data"]["dev_code"]
    return client.post("/api/v1/account/login", json={"phone": phone, "code": code}, headers=TZ_HEADER).get_json()["data"]


def _parse_ndjson(resp):
    raw = resp.get_data(as_text=True)
    return [json.loads(line) for line in raw.splitlines() if line.strip()]


def test_default_profile_and_select_avatar_upsert_preserves_intimacy(app, client):
    """未选形象默认 avatar_id='a1'、intimacy=0；重复选形象 upsert 且保留亲密度；非法 422。"""
    tok = _login_user(client, "13910000001")["access_token"]

    prof = client.get("/api/v1/twin/profile", headers=auth(tok))
    assert prof.status_code == 200
    pdata = prof.get_json()["data"]
    assert pdata["avatar_id"] == "a1"
    assert pdata["intimacy"] == 0
    assert pdata["level"] == 1
    assert pdata["personality"]

    bad = client.post("/api/v1/twin/config", json={"avatar_id": "avatar_1"}, headers=auth(tok))
    assert bad.status_code == 422 and bad.get_json()["error"]["code"] == "VALIDATION_ERROR"

    sel1 = client.post("/api/v1/twin/config", json={"avatar_id": "a2"}, headers=auth(tok))
    assert sel1.status_code == 200 and sel1.get_json()["data"]["avatar_id"] == "a2"

    # 先增加亲密度，再切换形象：intimacy 必须保留且 twin_profile 仅 1 行
    inc = client.post("/api/v1/twin/intimacy", json={"event_type": "daily_login"}, headers=auth(tok))
    assert inc.status_code == 200 and inc.get_json()["data"]["intimacy"] == 3

    sel2 = client.post("/api/v1/twin/config", json={"avatar_id": "a3"}, headers=auth(tok))
    assert sel2.status_code == 200
    d2 = sel2.get_json()["data"]
    assert d2["avatar_id"] == "a3" and d2["intimacy"] == 3

    with app.app_context():
        assert db.session.query(TwinProfile).count() == 1


def test_twin_persona_reflects_account_questionnaire_twn01(client):
    """TWN-01：复用 account 25 题问卷结果生成学伴人格与薄弱项，不重复采集。"""
    tok = _login_user(client, "13910000002")["access_token"]
    answers = [{"question_id": f"Q{i}", "value": None} for i in range(1, 26)]
    answers[16]["value"] = "温柔鼓励"
    answers[19]["value"] = "温柔知性"
    answers[21]["value"] = ["数学与逻辑推导"]

    qresp = client.post("/api/v1/account/questionnaire", json={"answers": answers}, headers=auth(tok))
    assert qresp.status_code == 200
    acc_profile = qresp.get_json()["data"]

    tresp = client.get("/api/v1/twin/profile", headers=auth(tok))
    assert tresp.status_code == 200
    tdata = tresp.get_json()["data"]
    assert tdata["personality"] == acc_profile["personality"]
    assert tdata["weakness"] == acc_profile["weakness"]


def test_intimacy_monotonic_and_level_upgrade(client):
    """TWN-07：亲密度只增不减，达到阈值自动升级；非法事件 422。"""
    tok = _login_user(client, "13910000003")["access_token"]

    bad = client.post("/api/v1/twin/intimacy", json={"event_type": "unknown"}, headers=auth(tok))
    assert bad.status_code == 422

    # 4 次 proactive_click (+5) 达到 20 分升至 Lv.2
    last = None
    for expected in (5, 10, 15, 20):
        resp = client.post("/api/v1/twin/intimacy", json={"event_type": "proactive_click"}, headers=auth(tok))
        assert resp.status_code == 200
        last = resp.get_json()["data"]
        assert last["intimacy"] == expected
    assert last["level"] == 2
    assert last["level_title"] == "默契搭子"

    prof = client.get("/api/v1/twin/profile", headers=auth(tok)).get_json()["data"]
    assert prof["intimacy"] == 20 and prof["level"] == 2


def test_stream_chat_ndjson_history_match_and_no_double_intimacy(client):
    """TWN-03 + TWN-08：NDJSON 流式对话落双消息、刷新历史查到同一对 ID、不在流接口重复加亲密度。"""
    tok = _login_user(client, "13910000004")["access_token"]

    resp = client.post(
        "/api/v1/twin/messages",
        json={"content": "  我做题时总是忘记检查符号，怎么办？  "},
        headers={**auth(tok), "Accept": "application/x-ndjson"},
    )
    assert resp.status_code == 200
    assert resp.headers["Content-Type"] == NDJSON_MIMETYPE
    assert resp.headers["Cache-Control"] == "no-cache"
    assert resp.headers["X-Accel-Buffering"] == "no"

    events = _parse_ndjson(resp)
    deltas = [e for e in events if e.get("type") == "delta"]
    dones = [e for e in events if e.get("type") == "done"]
    assert len(deltas) >= 2
    assert len(dones) == 1

    done_data = dones[0]["data"]
    user_msg = done_data["user_message"]
    bot_msg = done_data["message"]
    assert isinstance(user_msg["id"], int) and isinstance(bot_msg["id"], int)
    assert user_msg["id"] < bot_msg["id"]
    assert user_msg["role"] == "user"
    assert user_msg["content"] == "我做题时总是忘记检查符号，怎么办？"
    assert user_msg["created_at"].endswith("Z")
    assert bot_msg["role"] == "assistant"
    assert bot_msg["content"] == "".join(d["text"] for d in deltas)
    assert bot_msg["created_at"].endswith("Z")

    # 刷新历史：新到旧，查到完全同一对 ID，无下一页时 next_before_id=None
    hist = client.get("/api/v1/twin/messages", headers=auth(tok))
    assert hist.status_code == 200
    hdata = hist.get_json()["data"]
    assert hdata["next_before_id"] is None
    assert [m["id"] for m in hdata["items"]] == [bot_msg["id"], user_msg["id"]]
    assert hdata["items"][0] == bot_msg
    assert hdata["items"][1] == user_msg

    # 对话接口本身不加亲密度，由前端单独调 POST /twin/intimacy 计分，避免加两次
    assert client.get("/api/v1/twin/profile", headers=auth(tok)).get_json()["data"]["intimacy"] == 0
    inc = client.post("/api/v1/twin/intimacy", json={"event_type": "chat"}, headers=auth(tok))
    assert inc.status_code == 200 and inc.get_json()["data"]["intimacy"] == 2


def test_stream_chat_emotion_detection_twn05(client):
    """TWN-05：消极/开心/平静情绪识别更新 twin_profile.emotion，低落时不催促。"""
    tok = _login_user(client, "13910000005")["access_token"]

    r1 = client.post("/api/v1/twin/messages", json={"content": "高数太难了，我快崩溃了学不进去"}, headers=auth(tok))
    assert r1.status_code == 200
    e1 = _parse_ndjson(r1)
    assert "缓口气" in e1[-1]["data"]["message"]["content"]
    assert client.get("/api/v1/twin/profile", headers=auth(tok)).get_json()["data"]["emotion"] == "crushed"

    r2 = client.post("/api/v1/twin/messages", json={"content": "今天终于搞定线代大题了，太棒了"}, headers=auth(tok))
    assert r2.status_code == 200
    assert _parse_ndjson(r2)[-1]["type"] == "done"
    assert client.get("/api/v1/twin/profile", headers=auth(tok)).get_json()["data"]["emotion"] == "happy"


def test_stream_chat_validation_mid_interrupt_rollback_and_quota(app, client, monkeypatch):
    """空白/超长 422；中途断流不落库（零孤儿 user 消息）；日额度超限首行前返回 HTTP 429。"""
    tok = _login_user(client, "13910000006")["access_token"]

    for bad_content in ("", "   \n\t  ", "字" * 501):
        r = client.post("/api/v1/twin/messages", json={"content": bad_content}, headers=auth(tok))
        assert r.status_code == 422 and r.get_json()["error"]["code"] == "VALIDATION_ERROR"

    # 模拟流发出一片后上游中断：返回 STREAM_INTERRUPTED 且无 done、数据库 0 条消息
    def _broken_stream(*args, **kwargs):
        def _gen():
            yield "先看第一步，"
            raise ai_client.AIClientError()

        return _gen()

    monkeypatch.setattr(ai_client, "stream_chat", _broken_stream)
    broken = client.post("/api/v1/twin/messages", json={"content": "帮我看看这题"}, headers=auth(tok))
    assert broken.status_code == 200
    events = _parse_ndjson(broken)
    assert events == [
        {"type": "delta", "text": "先看第一步，"},
        {"error": {"code": STREAM_INTERRUPTED_CODE, "message": "生成中断，请重试"}},
    ]
    with app.app_context():
        assert db.session.query(TwinMessage).count() == 0

    # 恢复正常 stream_chat 并测额度超限：第 2 次在首行前直接返回 HTTP 429 JSON
    monkeypatch.undo()
    monkeypatch.setitem(app.config, "AI_DAILY_QUOTA_PER_USER", 1)
    ok = client.post("/api/v1/twin/messages", json={"content": "重新发一次"}, headers=auth(tok))
    assert ok.status_code == 200 and _parse_ndjson(ok)[-1]["type"] == "done"

    over = client.post("/api/v1/twin/messages", json={"content": "超额消息"}, headers=auth(tok))
    assert over.status_code == 429 and over.get_json()["error"]["code"] == "AI_QUOTA_EXCEEDED"


def test_history_cursor_pagination_and_cross_user_isolation(app, client):
    """TWN-08 游标分页精准翻页 + 跨用户完全隔离 + 锁定账号 401。"""
    u1 = _login_user(client, "13910000007")
    u2 = _login_user(client, "13910000008")
    t1, t2 = u1["access_token"], u2["access_token"]

    all_ids = []
    for i in range(1, 4):
        ev = _parse_ndjson(client.post("/api/v1/twin/messages", json={"content": f"第{i}轮提问"}, headers=auth(t1)))
        done = ev[-1]["data"]
        all_ids.extend([done["user_message"]["id"], done["message"]["id"]])

    # 3 轮 = 6 条消息，limit=2 翻 3 页
    seen = []
    cursor = None
    pages = 0
    while True:
        url = f"/api/v1/twin/messages?limit=2" + (f"&before_id={cursor}" if cursor else "")
        page = client.get(url, headers=auth(t1)).get_json()["data"]
        pages += 1
        seen.extend(m["id"] for m in page["items"])
        cursor = page["next_before_id"]
        if cursor is None:
            break
    assert pages == 3
    assert seen == list(reversed(all_ids))

    # 用户 2 完全看不到用户 1 的历史与配置
    p2 = client.get("/api/v1/twin/messages", headers=auth(t2)).get_json()["data"]
    assert p2 == {"items": [], "next_before_id": None}

    # 锁定账号访问返回 401
    with app.app_context():
        db.session.get(UserAccount, u2["user"]["id"]).status = "locked"
        db.session.commit()
    locked = client.get("/api/v1/twin/profile", headers=auth(t2))
    assert locked.status_code == 401 and locked.get_json()["error"]["code"] == "UNAUTHORIZED"


def test_future_twin_endpoints_stay_501(client):
    """标「后续」的 2 个 V0.3 twin 端点保持 501。"""
    tok = _login_user(client, "13910000009")["access_token"]
    assert client.post("/api/v1/twin/memory/search", json={"query": "高数"}, headers=auth(tok)).status_code == 501
    assert client.get("/api/v1/twin/proactive", headers=auth(tok)).status_code == 501


def test_twn05_get_mood_default_transitions_cross_day_and_dirty_fallback(app, client):
    """TWN-05 W7：GET /twin/mood 默认 calm、对话情绪联动与语气策略、跨天 mood_today 归空、脏数据降级与隔离。"""
    from datetime import timedelta

    u1 = _login_user(client, "13910000011")
    u2 = _login_user(client, "13910000012")
    t1, t2 = u1["access_token"], u2["access_token"]

    # 1. 新用户未对话：默认 calm、mood_today=""、reduce_push=False、updated_at=None
    m0 = client.get("/api/v1/twin/mood", headers=auth(t1))
    assert m0.status_code == 200
    d0 = m0.get_json()["data"]
    assert d0["emotion"] == "calm"
    assert d0["mood_today"] == ""
    assert d0["tone"] == "calm"
    assert d0["reduce_push"] is False
    assert d0["updated_at"] is None
    assert d0["label"] and d0["tone_guidance"]

    # 2. 对话触发低落情绪 → crushed + empathy + reduce_push=True
    _parse_ndjson(client.post("/api/v1/twin/messages", json={"content": "太难了我好崩溃撑不住了"}, headers=auth(t1)))
    d1 = client.get("/api/v1/twin/mood", headers=auth(t1)).get_json()["data"]
    assert d1["emotion"] == "crushed" and d1["mood_today"] == "crushed"
    assert d1["tone"] == "empathy" and d1["reduce_push"] is True
    assert d1["updated_at"].endswith("Z")

    # 跨用户隔离：u2 仍为 calm
    assert client.get("/api/v1/twin/mood", headers=auth(t2)).get_json()["data"]["emotion"] == "calm"

    # 3. 焦虑与开心情绪切换
    _parse_ndjson(client.post("/api/v1/twin/messages", json={"content": "我好焦虑老是记不住"}, headers=auth(t1)))
    d2 = client.get("/api/v1/twin/mood", headers=auth(t1)).get_json()["data"]
    assert d2["emotion"] == "anxious" and d2["mood_today"] == "anxious" and d2["tone"] == "encourage" and d2["reduce_push"] is False

    _parse_ndjson(client.post("/api/v1/twin/messages", json={"content": "今天满分搞定了太棒了"}, headers=auth(t1)))
    d3 = client.get("/api/v1/twin/mood", headers=auth(t1)).get_json()["data"]
    assert d3["emotion"] == "happy" and d3["mood_today"] == "happy" and d3["tone"] == "celebrate"

    # 4. 跨天：历史消息全落在 2 天前 → emotion 保持与 /twin/profile 一致，但 mood_today 自动归空
    with app.app_context():
        for msg in db.session.query(TwinMessage).filter_by(user_id=u1["user"]["id"]).all():
            msg.created_at = msg.created_at - timedelta(days=2)
        db.session.commit()
    d4 = client.get("/api/v1/twin/mood", headers=auth(t1)).get_json()["data"]
    assert d4["emotion"] == "happy" and d4["mood_today"] == ""

    # 5. 脏值降级 calm + 锁定账号 401
    with app.app_context():
        prof = db.session.query(TwinProfile).filter_by(user_id=u1["user"]["id"]).one()
        prof.emotion = "invalid_emotion"
        db.session.commit()
    assert client.get("/api/v1/twin/mood", headers=auth(t1)).get_json()["data"]["emotion"] == "calm"

    with app.app_context():
        db.session.get(UserAccount, u2["user"]["id"]).status = "locked"
        db.session.commit()
    assert client.get("/api/v1/twin/mood", headers=auth(t2)).status_code == 401


def test_twn07_daily_login_intimacy_idempotent_timezone_and_next_day(app, client):
    """TWN-07 W7：daily_login 按客户端自然日幂等（同日与切回旧时区均返回 delta=0），次日恢复 +3，chat/proactive_click 不受限。"""
    u = _login_user(client, "13910000013")
    tok = u["access_token"]
    uid = u["user"]["id"]

    # 1. 当日首次 daily_login（最东时区 UTC+14）→ +3
    east_headers = {"X-Client-Timezone": "Pacific/Kiritimati", "Authorization": "Bearer " + tok}
    west_headers = {"X-Client-Timezone": "Pacific/Honolulu", "Authorization": "Bearer " + tok}

    r1 = client.post("/api/v1/twin/intimacy", json={"event_type": "daily_login"}, headers=east_headers).get_json()["data"]
    assert r1["delta"] == 3 and r1["intimacy"] == 3

    # 将 updated_at 回拨为历史时间，验证后续幂等重复调用绝不空写污染 twin_profile.updated_at
    with app.app_context():
        from datetime import datetime
        sentinel_ts = datetime(2026, 12, 1, 8, 0, 0)
        prof = db.session.query(TwinProfile).filter_by(user_id=uid).one()
        prof.updated_at = sentinel_ts
        db.session.commit()

    # 2. 同日重复调用 → delta=0 不重复累加，且不修改 updated_at
    r2 = client.post("/api/v1/twin/intimacy", json={"event_type": "daily_login"}, headers=east_headers).get_json()["data"]
    assert r2["delta"] == 0 and r2["intimacy"] == 3
    with app.app_context():
        assert db.session.query(TwinProfile).filter_by(user_id=uid).one().updated_at == sentinel_ts

    # 3. 切回最西时区（本地日期比 UTC+14 晚一天）企图刷分 → 单调日期防回退，delta=0
    r_back = client.post("/api/v1/twin/intimacy", json={"event_type": "daily_login"}, headers=west_headers).get_json()["data"]
    assert r_back["delta"] == 0 and r_back["intimacy"] == 3

    # 4. 同日 chat 与 proactive_click 照常累加
    r_chat = client.post("/api/v1/twin/intimacy", json={"event_type": "chat"}, headers=auth(tok)).get_json()["data"]
    assert r_chat["delta"] == 2 and r_chat["intimacy"] == 5

    # 5. 进入次日（将记录日期回拨至过去一天）→ daily_login 恢复 +3
    with app.app_context():
        prof = db.session.query(TwinProfile).filter_by(user_id=uid).one()
        prof.last_daily_login_date = "2020-01-01"
        db.session.commit()
    r_next = client.post("/api/v1/twin/intimacy", json={"event_type": "daily_login"}, headers=auth(tok)).get_json()["data"]
    assert r_next["delta"] == 3 and r_next["intimacy"] == 8


def test_twin_emotion_false_positive_and_huge_before_id_validation(client):
    """含“不错”及否定前缀的正向表达不再误判为消极情绪；超大 before_id 返回 422 而非 500。"""
    from app.modules.twin.service import detect_emotion

    tok = _login_user(client, "13910000010")["access_token"]

    r = client.post("/api/v1/twin/messages", json={"content": "今天状态不错，终于搞定了！"}, headers=auth(tok))
    assert r.status_code == 200
    assert _parse_ndjson(r)[-1]["type"] == "done"
    assert client.get("/api/v1/twin/profile", headers=auth(tok)).get_json()["data"]["emotion"] == "happy"

    # 否定前缀屏蔽：正向坚持与未出错不误标 crushed / anxious；否定开心不误标 happy
    assert detect_emotion("我绝不放弃考研，一定要上岸！")[0] == "calm"
    assert detect_emotion("不要放弃，今天终于搞定一套卷子！")[0] == "happy"
    assert detect_emotion("今天一套题都没做错，好开心！")[0] == "happy"
    assert detect_emotion("一点都不慌，也不用担心，完全不焦虑")[0] == "calm"
    assert detect_emotion("今天完全没搞定这题，一点都不开心")[0] == "calm"
    # 同一句前否定后肯定时仍正确识别真实消极情绪
    assert detect_emotion("本来不想放弃，但现在真的放弃了")[0] == "crushed"
    assert detect_emotion("我不是不想学，就是真的学不进去")[0] == "crushed"

    overflow = client.get("/api/v1/twin/messages?before_id=99999999999999999999999", headers=auth(tok))
    assert overflow.status_code == 422 and overflow.get_json()["error"]["code"] == "VALIDATION_ERROR"
