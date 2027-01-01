"""V1.0 LOS 决策闭环全量回归测试（LOS-03~07）：
1. LOS-03 GET /los/rules：冷启动幂等补种 5 条规则、优先级排序、不覆盖后台自定义配置、鉴权隔离；
2. LOS-04/07 POST /los/decisions/evaluate：
   - 空画像零触发且不消耗 AI 额度；
   - 自动刷新画像（无需手动先调 /profile/rebuild）；
   - 4 条学习规则命中 + 每日总上限 3 条截断 + target_modules 定向过滤；
   - 单规则 24h 冷却 + 跨时区切换防绕过（滚动 24h 双校验）；
   - 客户端本地夜间静默（22:30–07:30）拦截催学、允许 crushed_care 安抚；
   - crushed 情绪抑制全部催学并严禁催促词；
   - use_ai=True 正常润色（含 Markdown 围栏 JSON）及 LLM 429/502/畸形输出/禁词越界无感降级纯规则（绝不 500/429）；
   - 绝不反向写 6 个业务模块表；
3. LOS-05 GET /los/signals：多维筛选、分页、跨用户隔离、只读等效过期态投射（零写库）；
4. LOS-06 POST /los/signals/{id}/feedback：完整状态机（pending->accepted->completed 复用唯一反馈行、dismissed/completed/expired 409 LOS_SIGNAL_CONFLICT、越权/越界 404、非法入参 422）；
5. LOS-06 GET /los/stats：0 样本 null 比率、<5 样本 sufficient_sample=false、>=5 样本 sufficient_sample=true、时间窗口过滤与跨用户隔离。
"""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.common import ai_client
from app.common.errors import ApiError
from app.extensions import db
from app.modules.account.models import UserAccount
from app.modules.los import service as los_service
from app.modules.los.models import LosRule, LosSignal, LosSignalFeedback
from app.modules.timer.models import TimerSession
from conftest import TZ_HEADER, auth


def _login_phone(client, phone: str) -> tuple[str, int]:
    otp = client.post("/api/v1/account/otp/send", json={"phone": phone}, headers=TZ_HEADER).get_json()["data"]["dev_code"]
    resp = client.post(
        "/api/v1/account/login",
        json={"phone": phone, "code": otp, "device_id": f"los-{phone[-4:]}", "platform": "ios"},
        headers=TZ_HEADER,
    )
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    return data["access_token"], data["user"]["id"]


def _post_event(client, token: str, *, event_name: str, event_id: str, source_module: str, payload: dict):
    resp = client.post(
        "/api/v1/los/events",
        json={
            "event_name": event_name,
            "event_id": event_id,
            "source_module": source_module,
            "payload": payload,
        },
        headers=auth(token),
    )
    assert resp.status_code in (200, 201), resp.get_json()
    return resp.get_json()["data"]


def _seed_all_four_study_triggers(client, token: str, prefix: str):
    """写入触发全部 4 条学习规则的最小事件集（高中断专注 + 未掌握错题 + 低分闪卡 + 0 次宫殿复习）。"""
    _post_event(
        client,
        token,
        event_name="timer.completed",
        event_id=f"{prefix}-t1",
        source_module="timer",
        payload={"duration_sec": 900, "interrupted": True, "subject_tag": "数学"},
    )
    _post_event(
        client,
        token,
        event_name="timer.completed",
        event_id=f"{prefix}-t2",
        source_module="timer",
        payload={"duration_sec": 1200, "interrupted": False, "subject_tag": "数学"},
    )
    _post_event(
        client,
        token,
        event_name="solve.wrong_added",
        event_id=f"{prefix}-w1",
        source_module="solve",
        payload={"subject_tag": "数学"},
    )
    _post_event(
        client,
        token,
        event_name="solve.wrong_added",
        event_id=f"{prefix}-w2",
        source_module="solve",
        payload={"subject_tag": "数学"},
    )
    for idx, q in enumerate((1, 2, 2), start=1):
        _post_event(
            client,
            token,
            event_name="brain.flashcard_reviewed",
            event_id=f"{prefix}-fc{idx}",
            source_module="brain",
            payload={"quality": q, "subject_tag": "数学"},
        )


def test_los03_list_rules_idempotent_seed_preserves_customizations_and_auth(client):
    """LOS-03：GET /los/rules 自动补种 5 条默认规则按优先级降序返回，且不覆盖已有自定义配置。"""
    assert client.get("/api/v1/los/rules", headers=TZ_HEADER).status_code == 401
    tok, uid = _login_phone(client, "13800160001")

    r1 = client.get("/api/v1/los/rules", headers=auth(tok))
    assert r1.status_code == 200
    items = r1.get_json()["data"]["items"]
    assert [it["code"] for it in items] == [
        "crushed_care",
        "focus_high_interrupt",
        "weakness_subject_drill",
        "flashcard_low_retention",
        "palace_review_nudge",
    ]
    assert [it["priority"] for it in items] == [100, 80, 70, 65, 50]

    # 模拟管理员在 DB 调整规则参数与停用状态，再次 GET 绝不覆盖
    with client.application.app_context():
        rule = db.session.execute(db.select(LosRule).where(LosRule.code == "palace_review_nudge")).scalar_one()
        rule.enabled = False
        rule.cooldown_hours = 48
        db.session.commit()

    r2 = client.get("/api/v1/los/rules", headers=auth(tok))
    assert r2.status_code == 200
    by_code = {it["code"]: it for it in r2.get_json()["data"]["items"]}
    assert by_code["palace_review_nudge"]["enabled"] is False
    assert by_code["palace_review_nudge"]["cooldown_hours"] == 48

    # 冻结账号返回 401
    with client.application.app_context():
        db.session.get(UserAccount, uid).status = "locked"
        db.session.commit()
    assert client.get("/api/v1/los/rules", headers=auth(tok)).status_code == 401


def test_los04_07_evaluate_rules_daily_cap_cooldown_tz_guard_and_zero_quota_on_empty(client, monkeypatch):
    """LOS-04/07：空画像零触发不扣额度；自动重放画像；4 规则命中按日总上限 3 截断；单规则冷却与跨时区防绕过。"""
    tok, uid = _login_phone(client, "13800160002")
    daytime_utc = datetime(2026, 12, 31, 6, 0, 0)  # 上海 14:00 活跃时段
    monkeypatch.setattr(los_service, "utcnow_naive", lambda: daytime_utc)

    # 1. 空用户传 use_ai=True：零触发且绝不调用 LLM / 不扣配额
    called = {"llm": 0}
    orig_complete = ai_client.complete_chat

    def _spy_complete(*args, **kwargs):
        called["llm"] += 1
        return orig_complete(*args, **kwargs)

    monkeypatch.setattr(ai_client, "complete_chat", _spy_complete)
    r_empty = client.post("/api/v1/los/decisions/evaluate", json={"use_ai": True}, headers=auth(tok))
    assert r_empty.status_code == 200
    d_empty = r_empty.get_json()["data"]
    assert d_empty == {"generated": [], "active_signals": [], "suppressed_reasons": [], "fallback_to_rule": False}
    assert called["llm"] == 0

    # 2. 写入 4 条学习触发事件（不手动调 /profile/rebuild），直接 evaluate 自动刷新画像
    _seed_all_four_study_triggers(client, tok, "cap")
    r_eval = client.post("/api/v1/los/decisions/evaluate", json={"use_ai": False}, headers=auth(tok))
    assert r_eval.status_code == 200
    d_eval = r_eval.get_json()["data"]
    assert d_eval["fallback_to_rule"] is False
    # 4 条命中但每日总上限为 3：高优先级前 3 条生成，第 4 条 palace_review_nudge 被 daily_total_limit 抑制
    assert [s["rule_code"] for s in d_eval["generated"]] == [
        "focus_high_interrupt",
        "weakness_subject_drill",
        "flashcard_low_retention",
    ]
    assert all(s["source"] == "rule" and s["status"] == "pending" for s in d_eval["generated"])
    assert "daily_total_limit" in d_eval["suppressed_reasons"]
    assert len(d_eval["active_signals"]) == 3

    # 确认绝未反向写任何业务模块表（例如 timer_session 仍为 0）
    with client.application.app_context():
        assert db.session.query(TimerSession).filter_by(user_id=uid).count() == 0

    # 3. 同一时段重复评估 → 受每日总上限拦截，零新增
    r_again = client.post("/api/v1/los/decisions/evaluate", json={}, headers=auth(tok))
    assert r_again.status_code == 200
    d_again = r_again.get_json()["data"]
    assert d_again["generated"] == []
    assert "daily_total_limit" in d_again["suppressed_reasons"]

    # 4. 切换客户端时区到前一天（Pacific/Honolulu = UTC-10）企图绕过日上限 → 被滚动 24h 双校验拦截
    r_tz = client.post(
        "/api/v1/los/decisions/evaluate",
        json={},
        headers={**auth(tok), "X-Client-Timezone": "Pacific/Honolulu"},
    )
    assert r_tz.status_code == 200
    assert r_tz.get_json()["data"]["generated"] == []
    assert "daily_total_limit" in r_tz.get_json()["data"]["suppressed_reasons"]

    # 5. 推进 12 小时（仍在 24h 冷却期内，次日上海 02:00 换用白天 UTC+2 测冷却）：单规则冷却拦住前 3 条
    shanghai = ZoneInfo("Asia/Shanghai")
    with client.application.app_context():
        # 手动把前 2 条信号创建时间回拨 12h，验证第 12h 时仍受 24h 冷却，推进 25h 后可重新触发
        for sig in db.session.query(LosSignal).filter_by(user_id=uid).all():
            sig.created_at = daytime_utc - timedelta(hours=12)
        db.session.commit()

        res_cool = los_service.evaluate_decisions(
            uid,
            {"use_ai": False, "target_modules": ["solve"]},
            client_tz=shanghai,
            now_utc=daytime_utc + timedelta(hours=2),
        )
        assert res_cool["generated"] == []
        assert any(r.startswith("rule_cooldown:weakness_subject_drill") or r == "daily_total_limit" for r in res_cool["suppressed_reasons"])

        # 推进到 30 小时后（超过 24h 冷却与 24h 滚动窗口）：target_modules=["palace"] 精准只生成 1 条
        res_next_day = los_service.evaluate_decisions(
            uid,
            {"use_ai": False, "target_modules": ["palace"]},
            client_tz=shanghai,
            now_utc=daytime_utc + timedelta(hours=26),
        )
        assert [s["rule_code"] for s in res_next_day["generated"]] == ["palace_review_nudge"]
        assert res_next_day["generated"][0]["action_payload"]["route"] == "/pages/palace/index"


def test_los04_07_quiet_hours_crushed_suppress_and_ai_polish_fallback(client, monkeypatch):
    """LOS-04/07：夜间静默拦催学、crushed 抑制催学并禁催促词、AI 润色成功与 429/502/畸形/禁词降级纯规则。"""
    tok, uid = _login_phone(client, "13800160003")
    _seed_all_four_study_triggers(client, tok, "guard")
    shanghai = ZoneInfo("Asia/Shanghai")

    # 1. 客户端本地夜间 23:00（UTC 15:00）：全部学习信号被 quiet_hours 抑制，不扣 AI 额度
    night_utc = datetime(2026, 12, 31, 15, 0, 0)  # 上海 23:00
    with client.application.app_context():
        r_night = los_service.evaluate_decisions(uid, {"use_ai": True}, client_tz=shanghai, now_utc=night_utc)
        assert r_night["generated"] == []
        assert "quiet_hours" in r_night["suppressed_reasons"]
        assert r_night["fallback_to_rule"] is False

    # 2. 清晨 07:29（UTC 23:29）同样静默
    early_utc = datetime(2026, 12, 30, 23, 29, 0)  # 上海 07:29
    with client.application.app_context():
        r_early = los_service.evaluate_decisions(uid, {"use_ai": False}, client_tz=shanghai, now_utc=early_utc)
        assert r_early["generated"] == []
        assert "quiet_hours" in r_early["suppressed_reasons"]

    # 3. 情绪变为 crushed：即使在白天，全部 4 条催学被 crushed_suppress 抑制，仅输出 crushed_care
    _post_event(
        client,
        tok,
        event_name="twin.emotion_updated",
        event_id="emo-crushed-1",
        source_module="twin",
        payload={"emotion": "crushed"},
    )
    day_utc = datetime(2026, 12, 31, 4, 0, 0)  # 上海 12:00

    # 3a. 模拟 AI 润色返回含催学禁词「刷题」→ 被安全过滤器丢弃，自动降级纯规则且 fallback_to_rule=True
    monkeypatch.setattr(
        ai_client,
        "complete_chat",
        lambda *args, **kwargs: '[{"rule_code":"crushed_care","title":"快去刷题","content":"别偷懒抓紧打卡刷题"}]',
    )
    with client.application.app_context():
        r_crushed = los_service.evaluate_decisions(uid, {"use_ai": True}, client_tz=shanghai, now_utc=day_utc)
        assert r_crushed["fallback_to_rule"] is True
        assert "crushed_suppress" in r_crushed["suppressed_reasons"]
        assert [s["rule_code"] for s in r_crushed["generated"]] == ["crushed_care"]
        sig = r_crushed["generated"][0]
        assert sig["source"] == "rule"
        for bad_word in ("刷题", "打卡", "抓紧", "别偷懒"):
            assert bad_word not in (sig["title"] + sig["content"])

    # 4. 情绪恢复 calm，测 AI 润色：先测 429 超额降级 -> 502 异常降级 -> Markdown 围栏正常润色
    _post_event(
        client,
        tok,
        event_name="twin.emotion_updated",
        event_id="emo-calm-2",
        source_module="twin",
        payload={"emotion": "calm"},
    )
    day2_utc = day_utc + timedelta(days=2)

    def _raise_429(*args, **kwargs):
        raise ApiError("AI_QUOTA_EXCEEDED", "今日 AI 调用次数已达上限", 429)

    monkeypatch.setattr(ai_client, "complete_chat", _raise_429)
    with client.application.app_context():
        r_429 = los_service.evaluate_decisions(
            uid, {"use_ai": True, "target_modules": ["solve"]}, client_tz=shanghai, now_utc=day2_utc
        )
        assert r_429["fallback_to_rule"] is True
        assert len(r_429["generated"]) == 1 and r_429["generated"][0]["source"] == "rule"

    def _raise_502(*args, **kwargs):
        raise ai_client.AIClientError("upstream timeout")

    monkeypatch.setattr(ai_client, "complete_chat", _raise_502)
    with client.application.app_context():
        r_502 = los_service.evaluate_decisions(
            uid, {"use_ai": True, "target_modules": ["timer"]}, client_tz=shanghai, now_utc=day2_utc
        )
        assert r_502["fallback_to_rule"] is True
        assert len(r_502["generated"]) == 1 and r_502["generated"][0]["source"] == "rule"

    # Markdown 围栏 JSON 正常润色成功 -> source="ai", fallback_to_rule=False
    monkeypatch.setattr(
        ai_client,
        "complete_chat",
        lambda *args, **kwargs: (
            "```json\n"
            '[{"rule_code":"flashcard_low_retention","title":"先过一遍到期闪卡","content":"最近几张卡片掌握偏弱，花 5 分钟把到期卡片复盘一下吧。"}]\n'
            "```"
        ),
    )
    with client.application.app_context():
        r_ai = los_service.evaluate_decisions(
            uid, {"use_ai": True, "target_modules": ["brain"]}, client_tz=shanghai, now_utc=day2_utc
        )
        assert r_ai["fallback_to_rule"] is False
        assert len(r_ai["generated"]) == 1
        assert r_ai["generated"][0]["source"] == "ai"
        assert r_ai["generated"][0]["title"] == "先过一遍到期闪卡"

    # 5. 非 JSON 畸形回复降级纯规则 + 未 monkeypatch 的内置 mock_reply 正常走 AI 通道 + 宫殿已复习不再触发引导
    day4_utc = day2_utc + timedelta(days=2)
    monkeypatch.setattr(ai_client, "complete_chat", lambda *args, **kwargs: "抱歉，我无法按 JSON 输出。")
    with client.application.app_context():
        r_bad_json = los_service.evaluate_decisions(
            uid, {"use_ai": True, "target_modules": ["solve"]}, client_tz=shanghai, now_utc=day4_utc
        )
        assert r_bad_json["fallback_to_rule"] is True
        assert len(r_bad_json["generated"]) == 1 and r_bad_json["generated"][0]["source"] == "rule"

    monkeypatch.undo()
    _post_event(
        client,
        tok,
        event_name="palace.item_reviewed",
        event_id="palace-rev-1",
        source_module="palace",
        payload={"item_id": 1},
    )
    with client.application.app_context():
        # 已复习过宫殿 -> palace_review_nudge 不再触发
        r_no_palace = los_service.evaluate_decisions(
            uid, {"use_ai": True, "target_modules": ["palace"]}, client_tz=shanghai, now_utc=day4_utc
        )
        assert r_no_palace["generated"] == []
        # 使用真实内置 ai_client.complete_chat mock_reply -> source="ai", fallback_to_rule=False
        r_builtin_mock = los_service.evaluate_decisions(
            uid, {"use_ai": True, "target_modules": ["timer"]}, client_tz=shanghai, now_utc=day4_utc
        )
        assert r_builtin_mock["fallback_to_rule"] is False
        assert len(r_builtin_mock["generated"]) == 1 and r_builtin_mock["generated"][0]["source"] == "ai"

    # 6. 夜间 23:30 遇 crushed 情绪：催学仍被抑制，温和安抚 crushed_care 允许发出
    _post_event(
        client,
        tok,
        event_name="twin.emotion_updated",
        event_id="emo-crushed-night",
        source_module="twin",
        payload={"emotion": "crushed"},
    )
    day6_night_utc = datetime(2027, 1, 6, 15, 30, 0)  # 上海 23:30
    with client.application.app_context():
        r_night_care = los_service.evaluate_decisions(uid, {"use_ai": False}, client_tz=shanghai, now_utc=day6_night_utc)
        assert [s["rule_code"] for s in r_night_care["generated"]] == ["crushed_care"]
        assert "crushed_suppress" in r_night_care["suppressed_reasons"]
        assert los_service.get_active_signals_for_module(uid, "account") == []

    # 7. 扩展禁词过滤（「做题」「快学」）+ 跨极端时区 50h 回看窗口防白耗 LLM 额度
    tok_tz, uid_tz = _login_phone(client, "13800160006")
    _post_event(
        client,
        tok_tz,
        event_name="solve.wrong_added",
        event_id="tz-w1",
        source_module="solve",
        payload={"subject_tag": "数学"},
    )
    honolulu = ZoneInfo("Pacific/Honolulu")
    t_shanghai = datetime(2026, 12, 31, 0, 0, 0)   # 上海 2026-12-31 08:00（活跃时段，dedup_key=...:2026-12-31）
    t_honolulu = datetime(2027, 1, 1, 6, 0, 0)     # 30 小时后檀香山 2026-12-31 20:00（活跃时段，仍是 2026-12-31）
    llm_hits = {"n": 0}
    with client.application.app_context():
        r_first = los_service.evaluate_decisions(
            uid_tz, {"use_ai": False, "target_modules": ["solve"]}, client_tz=shanghai, now_utc=t_shanghai
        )
        assert len(r_first["generated"]) == 1

        def _count_llm(*args, **kwargs):
            llm_hits["n"] += 1
            return '[{"rule_code":"weakness_subject_drill","title":"不应调用","content":"不应调用"}]'

        monkeypatch.setattr(ai_client, "complete_chat", _count_llm)
        r_cross_tz = los_service.evaluate_decisions(
            uid_tz, {"use_ai": True, "target_modules": ["solve"]}, client_tz=honolulu, now_utc=t_honolulu
        )
        assert r_cross_tz["generated"] == []
        assert llm_hits["n"] == 0  # 50h 回看在 Phase A 即识别已有 dedup_key，绝不白扣 AI 额度

        # 新禁词「做题」「快学」拦截校验
        monkeypatch.setattr(
            ai_client,
            "complete_chat",
            lambda *args, **kwargs: '[{"rule_code":"crushed_care","title":"快学起来","content":"今天继续做题不能停"}]',
        )
        _post_event(
            client,
            tok_tz,
            event_name="twin.emotion_updated",
            event_id="tz-crushed",
            source_module="twin",
            payload={"emotion": "crushed"},
        )
        r_forbid = los_service.evaluate_decisions(
            uid_tz, {"use_ai": True}, client_tz=shanghai, now_utc=t_honolulu + timedelta(days=2)
        )
        assert r_forbid["fallback_to_rule"] is True
        assert r_forbid["generated"][0]["source"] == "rule"


def test_los05_06_signals_filter_expiry_feedback_state_machine_and_stats(client, monkeypatch):
    """LOS-05/06：信号筛选分页、只读过期态、反馈状态机（含 accepted->completed 复写与 409 冲突）、窗口统计与跨用户隔离。"""
    tok_a, uid_a = _login_phone(client, "13800160004")
    tok_b, uid_b = _login_phone(client, "13800160005")
    base_utc = datetime(2026, 12, 31, 5, 0, 0)  # 上海 13:00
    monkeypatch.setattr(los_service, "utcnow_naive", lambda: base_utc)

    # 0 样本统计：比率为 null、sufficient_sample=False；空 days 查询参数回退默认 30
    st0 = client.get("/api/v1/los/stats?days=", headers=auth(tok_a))
    assert st0.status_code == 200
    d0 = st0.get_json()["data"]
    assert d0["days"] == 30 and d0["total_signals"] == 0
    assert d0["adoption_rate"] is None and d0["completion_rate"] is None
    assert d0["sufficient_sample"] is False
    assert client.get("/api/v1/los/stats?days=0", headers=auth(tok_a)).status_code == 422
    assert client.get("/api/v1/los/stats?days=91", headers=auth(tok_a)).status_code == 422

    # 造 5 条跨模块信号给用户 A（其中 1 条已过期但 DB 仍为 pending，验证 GET 只读等效过期态）+ 1 条给用户 B
    with client.application.app_context():
        s1 = LosSignal(
            user_id=uid_a,
            rule_code="focus_high_interrupt",
            source="rule",
            target_module="timer",
            signal_type="focus_adjust",
            title="短专注建议",
            content="试试 15 分钟",
            priority=80,
            status="pending",
            dedup_key="s1",
            expires_at=base_utc + timedelta(hours=12),
            created_at=base_utc - timedelta(days=1),
        )
        s2 = LosSignal(
            user_id=uid_a,
            rule_code="weakness_subject_drill",
            source="ai",
            target_module="solve",
            signal_type="wrong_drill",
            title="数学错题巩固",
            content="重做 2 道导数错题",
            priority=70,
            status="pending",
            dedup_key="s2",
            expires_at=base_utc + timedelta(hours=12),
            created_at=base_utc - timedelta(days=2),
        )
        s3 = LosSignal(
            user_id=uid_a,
            rule_code="flashcard_low_retention",
            source="rule",
            target_module="brain",
            signal_type="flashcard_review",
            title="闪卡提醒",
            content="复习到期闪卡",
            priority=65,
            status="delivered",
            dedup_key="s3",
            expires_at=base_utc + timedelta(hours=12),
            created_at=base_utc - timedelta(days=3),
        )
        s4_overdue = LosSignal(
            user_id=uid_a,
            rule_code="palace_review_nudge",
            source="rule",
            target_module="palace",
            signal_type="palace_review",
            title="过期宫殿引导",
            content="已超时",
            priority=50,
            status="pending",
            dedup_key="s4",
            expires_at=base_utc - timedelta(hours=1),
            created_at=base_utc - timedelta(days=4),
        )
        s5_old = LosSignal(
            user_id=uid_a,
            rule_code="crushed_care",
            source="rule",
            target_module="twin",
            signal_type="emotional_care",
            title="历史安抚",
            content="40 天前记录",
            priority=100,
            status="completed",
            dedup_key="s5",
            expires_at=base_utc - timedelta(days=39),
            created_at=base_utc - timedelta(days=40),
        )
        s_b = LosSignal(
            user_id=uid_b,
            rule_code="weakness_subject_drill",
            source="rule",
            target_module="solve",
            signal_type="wrong_drill",
            title="B 的信号",
            content="跨用户隔离",
            priority=90,
            status="pending",
            dedup_key="sb",
            expires_at=base_utc + timedelta(hours=12),
            created_at=base_utc - timedelta(hours=2),
        )
        db.session.add_all([s1, s2, s3, s4_overdue, s5_old, s_b])
        db.session.commit()
        id1, id2, id3, id4, id_b = s1.id, s2.id, s3.id, s4_overdue.id, s_b.id

    # 1. LOS-05 GET /los/signals：active_only 仅返回未过期的 3 条，且 GET 绝不修改 s4_overdue 的库内原始行
    r_active = client.get("/api/v1/los/signals?active_only=true&page=1&page_size=2", headers=auth(tok_a))
    assert r_active.status_code == 200
    da = r_active.get_json()["data"]
    assert da["total"] == 3 and da["pending_count"] == 3 and len(da["items"]) == 2
    assert [it["id"] for it in da["items"]] == [id1, id2]

    # 按 status=expired 筛选能准确查到等效过期的 s4_overdue，且其序列化 status="expired"
    r_exp = client.get("/api/v1/los/signals?status=expired", headers=auth(tok_a))
    assert r_exp.status_code == 200
    d_exp = r_exp.get_json()["data"]
    assert d_exp["total"] == 1 and d_exp["items"][0]["id"] == id4 and d_exp["items"][0]["status"] == "expired"
    with client.application.app_context():
        # 验证 GET 纯只读：DB 原始列仍为 pending，未被 GET 偷偷写库
        assert db.session.get(LosSignal, id4).status == "pending"

    # 跨用户隔离：用户 B 只能看到自己的 1 条信号
    r_b = client.get("/api/v1/los/signals", headers=auth(tok_b))
    assert r_b.get_json()["data"]["total"] == 1 and r_b.get_json()["data"]["items"][0]["id"] == id_b

    # 2. LOS-06 POST /los/signals/{id}/feedback 状态机与隔离
    # 越权（操作 B 的信号）与越界 ID -> 404
    assert client.post(f"/api/v1/los/signals/{id_b}/feedback", json={"action": "accepted"}, headers=auth(tok_a)).status_code == 404
    assert client.post("/api/v1/los/signals/999999999999999999999/feedback", json={"action": "accepted"}, headers=auth(tok_a)).status_code == 404
    # 非法 action / 超长 note -> 422
    assert client.post(f"/api/v1/los/signals/{id1}/feedback", json={"action": "invalid"}, headers=auth(tok_a)).status_code == 422
    assert client.post(f"/api/v1/los/signals/{id1}/feedback", json={"action": "accepted", "note": "x" * 201}, headers=auth(tok_a)).status_code == 422

    # 过期信号提交反馈 -> 409 LOS_SIGNAL_CONFLICT 且零脏写
    r_exp_fb = client.post(f"/api/v1/los/signals/{id4}/feedback", json={"action": "accepted"}, headers=auth(tok_a))
    assert r_exp_fb.status_code == 409 and r_exp_fb.get_json()["error"]["code"] == "LOS_SIGNAL_CONFLICT"

    # s1: pending -> accepted -> completed（二次演进复用唯一反馈行，绝不撞 uk_los_feedback_user_signal）
    r_acc = client.post(f"/api/v1/los/signals/{id1}/feedback", json={"action": "accepted", "note": "开始 15 分钟专注"}, headers=auth(tok_a))
    assert r_acc.status_code == 200
    assert r_acc.get_json()["data"]["signal"]["status"] == "accepted"
    assert r_acc.get_json()["data"]["feedback"]["action"] == "accepted"

    # accepted -> accepted / accepted -> dismissed 均为 409 冲突
    assert client.post(f"/api/v1/los/signals/{id1}/feedback", json={"action": "accepted"}, headers=auth(tok_a)).status_code == 409
    assert client.post(f"/api/v1/los/signals/{id1}/feedback", json={"action": "dismissed"}, headers=auth(tok_a)).status_code == 409

    # accepted -> completed 成功
    r_comp = client.post(f"/api/v1/los/signals/{id1}/feedback", json={"action": "completed", "note": "已完成专注"}, headers=auth(tok_a))
    assert r_comp.status_code == 200
    assert r_comp.get_json()["data"]["signal"]["status"] == "completed"
    assert r_comp.get_json()["data"]["feedback"]["action"] == "completed"
    assert r_comp.get_json()["data"]["feedback"]["note"] == "已完成专注"

    # completed 终态再次提交 -> 409
    assert client.post(f"/api/v1/los/signals/{id1}/feedback", json={"action": "completed"}, headers=auth(tok_a)).status_code == 409

    # s2: pending -> accepted；s3: delivered -> dismissed；dismissed 终态再提交 -> 409
    assert client.post(f"/api/v1/los/signals/{id2}/feedback", json={"action": "accepted"}, headers=auth(tok_a)).status_code == 200
    assert client.post(f"/api/v1/los/signals/{id3}/feedback", json={"action": "dismissed", "note": "稍后再看"}, headers=auth(tok_a)).status_code == 200
    assert client.post(f"/api/v1/los/signals/{id3}/feedback", json={"action": "accepted"}, headers=auth(tok_a)).status_code == 409

    with client.application.app_context():
        assert db.session.query(LosSignalFeedback).filter_by(user_id=uid_a).count() == 3

    # 3. LOS-06 GET /los/stats 窗口统计
    # 30 天窗口包含 s1(completed), s2(accepted), s3(dismissed), s4(pending/overdue) = 4 条 (<5 -> sufficient_sample=False)
    st30 = client.get("/api/v1/los/stats?days=30", headers=auth(tok_a)).get_json()["data"]
    assert st30["total_signals"] == 4
    assert st30["accepted_count"] == 2      # s1(completed) + s2(accepted)
    assert st30["completed_count"] == 1     # s1
    assert st30["dismissed_count"] == 1     # s3
    assert st30["adoption_rate"] == 0.5
    assert st30["completion_rate"] == 0.25
    assert st30["sufficient_sample"] is False
    assert st30["by_module"]["timer"]["adoption_rate"] == 1.0
    assert st30["by_rule"]["flashcard_low_retention"]["dismissed"] == 1

    # 60 天窗口额外包含 s5_old(completed) = 5 条 (>=5 -> sufficient_sample=True)
    st60 = client.get("/api/v1/los/stats?days=60", headers=auth(tok_a)).get_json()["data"]
    assert st60["total_signals"] == 5
    assert st60["accepted_count"] == 3
    assert st60["completed_count"] == 2
    assert st60["adoption_rate"] == 0.6
    assert st60["completion_rate"] == 0.4
    assert st60["sufficient_sample"] is True

    # 用户 B 统计独立（1 条 pending）
    st_b = client.get("/api/v1/los/stats?days=30", headers=auth(tok_b)).get_json()["data"]
    assert st_b["total_signals"] == 1 and st_b["accepted_count"] == 0 and st_b["sufficient_sample"] is False
