"""palace 记忆宫殿测试：房间初始化、物品摆放/移动/删除、链接/复习。"""

import json
from datetime import date

from app.extensions import db
from app.modules.account.models import UserAccount
from app.modules.brain.models import BrainFile, BrainNote
from app.modules.palace.models import PalaceItem, PalaceRewardLog
from app.modules.solve.models import WrongQuestion
from app.modules.timer.models import TimerCheckin

TZ_NAME = "Asia/Shanghai"


def _headers(token):
    return {
        "X-Client-Timezone": TZ_NAME,
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
    }


def _get_room(client, token):
    return client.get("/api/v1/palace/room", headers=_headers(token))


def _create_item(client, token, payload):
    return client.post("/api/v1/palace/items", json=payload, headers=_headers(token))


def _patch_item(client, token, item_id, payload):
    return client.patch(f"/api/v1/palace/items/{item_id}", json=payload, headers=_headers(token))


def _delete_item(client, token, item_id):
    return client.delete(f"/api/v1/palace/items/{item_id}", headers=_headers(token))


def _link_item(client, token, item_id, payload):
    return client.post(f"/api/v1/palace/items/{item_id}/link", json=payload, headers=_headers(token))


def _review_item(client, token, item_id):
    return client.post(f"/api/v1/palace/items/{item_id}/review", headers=_headers(token))


def test_get_room_auto_init(client, token):
    """首次 GET /room 自动初始化默认房间与 2 件默认物品。"""
    resp = _get_room(client, token)
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["room"]["theme"] == "library"
    assert data["room"]["grid_w"] == 10
    assert data["room"]["grid_h"] == 10
    assert len(data["items"]) == 2
    by_type = {i["item_type"]: (i["grid_x"], i["grid_y"]) for i in data["items"]}
    assert by_type["bookshelf"] == (0, 0)
    assert by_type["desk"] == (1, 0)


def test_get_room_idempotent(client, token, app):
    """重复 GET /room 不重复建房间。"""
    first = _get_room(client, token).get_json()["data"]
    room_id = first["room"]["id"]
    second = _get_room(client, token).get_json()["data"]
    assert second["room"]["id"] == room_id
    assert len(second["items"]) == 2
    with app.app_context():
        from app.modules.palace.models import PalaceRoom
        assert db.session.query(PalaceRoom).filter_by(user_id=1).count() == 1


def test_create_item_ok(client, token):
    """POST /items 正常摆放，字段齐全。"""
    resp = _create_item(client, token, {"item_type": "plant", "grid_x": 5, "grid_y": 5})
    assert resp.status_code == 201
    data = resp.get_json()["data"]
    assert data["item_type"] == "plant"
    assert data["link_type"] == "none"
    assert data["review_count"] == 0
    assert (data["grid_x"], data["grid_y"]) == (5, 5)
    assert (data["grid_x"], data["grid_y"]) not in ((0, 0), (1, 0))


def test_create_item_out_of_bounds(client, token):
    """坐标越界 → 422。"""
    assert _create_item(client, token, {"item_type": "plant", "grid_x": 10, "grid_y": 0}).status_code == 422


def test_create_item_slot_limit(client, token):
    """塞满 20 件后再放 → 409 PALACE_SLOT_LIMIT。"""
    occupied = {(0, 0), (1, 0)}
    for x in range(10):
        for y in range(10):
            if len(occupied) >= 20:
                break
            if (x, y) in occupied:
                continue
            assert _create_item(client, token, {"item_type": "box", "grid_x": x, "grid_y": y}).status_code == 201
            occupied.add((x, y))
        if len(occupied) >= 20:
            break
    assert len(occupied) == 20
    resp = _create_item(client, token, {"item_type": "box", "grid_x": 9, "grid_y": 9})
    assert resp.status_code == 409
    assert resp.get_json()["error"]["code"] == "PALACE_SLOT_LIMIT"


def test_create_item_avoids_to_nearest(client, token):
    """目标格被占时避让到曼哈顿距离最小的空位 (0,1)。"""
    resp = _create_item(client, token, {"item_type": "box", "grid_x": 0, "grid_y": 0})
    assert resp.status_code == 201
    data = resp.get_json()["data"]
    assert (data["grid_x"], data["grid_y"]) == (0, 1)


def test_create_item_avoid_tie_prefers_smaller_y(client, token):
    """同距时 grid_y 更小者胜 → 避让到 (1,0)。"""
    room = _get_room(client, token).get_json()["data"]
    desk_id = next(i["id"] for i in room["items"] if i["item_type"] == "desk")
    assert _delete_item(client, token, desk_id).status_code == 200

    resp = _create_item(client, token, {"item_type": "box", "grid_x": 0, "grid_y": 0})
    assert resp.status_code == 201
    data = resp.get_json()["data"]
    assert (data["grid_x"], data["grid_y"]) == (1, 0)


def test_create_item_first_touch_initializes(client, token):
    """首次直接 POST /items 也会初始化默认物品。"""
    assert _create_item(client, token, {"item_type": "box", "grid_x": 2, "grid_y": 0}).status_code == 201
    data = _get_room(client, token).get_json()["data"]
    assert len(data["items"]) == 3


def test_update_name_strip(client, token):
    """PATCH name 去空白生效。"""
    item_id = _create_item(client, token, {"item_type": "box", "grid_x": 2, "grid_y": 0}).get_json()["data"]["id"]
    resp = _patch_item(client, token, item_id, {"name": "  我的书桌  "})
    assert resp.status_code == 200
    assert resp.get_json()["data"]["name"] == "我的书桌"


def test_update_item_occupied(client, token):
    """移动到已被占用的格 → 409 PALACE_SLOT_OCCUPIED。"""
    item_id = _create_item(client, token, {"item_type": "box", "grid_x": 2, "grid_y": 0}).get_json()["data"]["id"]
    resp = _patch_item(client, token, item_id, {"grid_x": 1, "grid_y": 0})
    assert resp.status_code == 409
    assert resp.get_json()["error"]["code"] == "PALACE_SLOT_OCCUPIED"


def test_update_item_validation(client, token):
    """越界 / 只传 grid_x / 空 body → 均 422。"""
    item_id = _create_item(client, token, {"item_type": "box", "grid_x": 2, "grid_y": 0}).get_json()["data"]["id"]
    assert _patch_item(client, token, item_id, {"grid_x": 10, "grid_y": 0}).status_code == 422
    assert _patch_item(client, token, item_id, {"grid_x": 3}).status_code == 422
    assert _patch_item(client, token, item_id, {}).status_code == 422


def test_update_item_same_slot(client, token):
    """移动到物品自己当前格 → 200（原地不动不算冲突）。"""
    item_id = _create_item(client, token, {"item_type": "box", "grid_x": 2, "grid_y": 0}).get_json()["data"]["id"]
    resp = _patch_item(client, token, item_id, {"grid_x": 2, "grid_y": 0})
    assert resp.status_code == 200
    assert (resp.get_json()["data"]["grid_x"], resp.get_json()["data"]["grid_y"]) == (2, 0)


def test_delete_item_ok(client, token):
    """删除普通物品 → 200 且 data == {}。"""
    item_id = _create_item(client, token, {"item_type": "box", "grid_x": 2, "grid_y": 0}).get_json()["data"]["id"]
    resp = _delete_item(client, token, item_id)
    assert resp.status_code == 200
    assert resp.get_json()["data"] == {}


def test_delete_reward_locked(client, token, app):
    """is_reward=true 的物品不可删除 → 409 PALACE_REWARD_LOCKED。"""
    room = _get_room(client, token).get_json()["data"]["room"]
    with app.app_context():
        item = PalaceItem(room_id=room["id"], user_id=1, item_type="lamp", grid_x=9, grid_y=9, is_reward=True)
        db.session.add(item)
        db.session.commit()
        reward_id = item.id
    resp = _delete_item(client, token, reward_id)
    assert resp.status_code == 409
    assert resp.get_json()["error"]["code"] == "PALACE_REWARD_LOCKED"


def test_other_user_item_not_found(client, token, app, other_user):
    """他人物品 PATCH/DELETE → 404。"""
    from app.common.auth import create_token
    with app.app_context():
        other_token = create_token(2)
    other_item = _create_item(client, other_token, {"item_type": "box", "grid_x": 2, "grid_y": 0}).get_json()["data"]
    assert _patch_item(client, token, other_item["id"], {"name": "x"}).status_code == 404
    assert _delete_item(client, token, other_item["id"]).status_code == 404


def test_link_wrong(client, token):
    """link 错题：link_type=wrong，name == question_text[:64]。"""
    item_id = _create_item(client, token, {"item_type": "frame", "grid_x": 2, "grid_y": 0}).get_json()["data"]["id"]
    question_text = "题干" * 40  # 80 字，超 64 触发截断
    resp = client.post("/api/v1/solve/sessions", json={"source": "manual", "question_text": question_text}, headers=_headers(token))
    lines = [json.loads(x) for x in resp.get_data(as_text=True).splitlines() if x.strip()]
    sid = next(x["data"]["session_id"] for x in lines if x.get("type") == "done")
    wrong_id = client.post("/api/v1/solve/wrongs", json={"session_id": sid}, headers=_headers(token)).get_json()["data"]["wrong"]["id"]

    resp = _link_item(client, token, item_id, {"link_type": "wrong", "link_id": wrong_id})
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["link_type"] == "wrong"
    assert data["name"] == question_text[:64]
    assert data["name"]


def test_link_missing_or_other(client, token, app, other_user):
    """link 不存在 / 越权资源 → 404。"""
    item_id = _create_item(client, token, {"item_type": "box", "grid_x": 2, "grid_y": 0}).get_json()["data"]["id"]
    assert _link_item(client, token, item_id, {"link_type": "wrong", "link_id": 999999}).status_code == 404
    with app.app_context():
        w = WrongQuestion(user_id=2, question_text="别人的题")
        db.session.add(w)
        db.session.commit()
        wid = w.id
    try:
        assert _link_item(client, token, item_id, {"link_type": "wrong", "link_id": wid}).status_code == 404
    finally:
        with app.app_context():
            db.session.query(WrongQuestion).filter_by(id=wid).delete()
            db.session.commit()


def test_link_overwrite_keeps_name(client, token, app):
    """重复 link 覆盖 link_id，name 已非空则不覆盖。"""
    item = _create_item(client, token, {"item_type": "frame", "grid_x": 2, "grid_y": 0, "name": "我的错题"}).get_json()["data"]
    item_id = item["id"]
    with app.app_context():
        w1 = WrongQuestion(user_id=1, question_text="题目一", question_hash="h1")
        w2 = WrongQuestion(user_id=1, question_text="题目二", question_hash="h2")
        db.session.add_all([w1, w2])
        db.session.commit()
        wid1, wid2 = w1.id, w2.id

    r1 = _link_item(client, token, item_id, {"link_type": "wrong", "link_id": wid1})
    assert r1.get_json()["data"]["name"] == "我的错题"
    assert r1.get_json()["data"]["link_id"] == wid1
    r2 = _link_item(client, token, item_id, {"link_type": "wrong", "link_id": wid2})
    assert r2.get_json()["data"]["link_id"] == wid2
    assert r2.get_json()["data"]["name"] == "我的错题"


def test_review_unlinked(client, token):
    """未绑定资源 review → 409 PALACE_ITEM_UNLINKED。"""
    item_id = _create_item(client, token, {"item_type": "box", "grid_x": 2, "grid_y": 0}).get_json()["data"]["id"]
    resp = _review_item(client, token, item_id)
    assert resp.status_code == 409
    assert resp.get_json()["error"]["code"] == "PALACE_ITEM_UNLINKED"


def test_review_ok(client, token, app):
    """review 正常：review_count=1、last_review_at 非空、返回 title/content。"""
    item = _create_item(client, token, {"item_type": "frame", "grid_x": 2, "grid_y": 0}).get_json()["data"]
    item_id = item["id"]
    with app.app_context():
        w = WrongQuestion(user_id=1, question_text="1+1=?", answer="2")
        db.session.add(w)
        db.session.commit()
        wid = w.id
    _link_item(client, token, item_id, {"link_type": "wrong", "link_id": wid})

    resp = _review_item(client, token, item_id)
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["item_id"] == item_id
    assert data["review_count"] == 1
    assert data["last_review_at"] is not None
    assert data["title"] == "1+1=?"
    assert data["content"] == "2"


def test_review_source_deleted(client, token, app):
    """错题被删后关联物品被解绑，物品保留，未关联状态复习 → 409。"""
    item = _create_item(client, token, {"item_type": "frame", "grid_x": 2, "grid_y": 0}).get_json()["data"]
    item_id = item["id"]
    with app.app_context():
        w = WrongQuestion(user_id=1, question_text="1+1=?", answer="2")
        db.session.add(w)
        db.session.commit()
        wid = w.id
    _link_item(client, token, item_id, {"link_type": "wrong", "link_id": wid})
    assert client.delete(f"/api/v1/solve/wrongs/{wid}", headers=_headers(token)).status_code == 200

    with app.app_context():
        item = db.session.get(PalaceItem, item_id)
        assert item is not None
        assert item.link_type == "none"
        assert item.link_id is None

    resp = _review_item(client, token, item_id)
    assert resp.status_code == 409
    assert resp.get_json()["error"]["code"] == "PALACE_ITEM_UNLINKED"


def test_oversized_item_id(client, token):
    """超大 id → 404（不许 500）。"""
    big = 9223372036854775808
    assert _patch_item(client, token, big, {"name": "x"}).status_code == 404
    assert _delete_item(client, token, big).status_code == 404


def test_link_brain_note(client, token, app):
    """link brain 笔记：name 取标题 strip 后前 64 字（长标题截断、带空白去空白）。"""
    item_id = _create_item(client, token, {"item_type": "frame", "grid_x": 2, "grid_y": 0}).get_json()["data"]["id"]
    long_title = "笔" * 70
    resp = client.post(
        "/api/v1/brain/notes",
        json={"title": long_title, "content_md": "# 笔记正文"},
        headers=_headers(token),
    )
    assert resp.status_code == 201
    note_id = resp.get_json()["data"]["id"]
    resp = _link_item(client, token, item_id, {"link_type": "note", "link_id": note_id})
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["link_type"] == "note"
    assert data["link_id"] == note_id
    assert data["name"] == long_title[:64]

    # 标题带首尾空白（直接播种，绕开 brain 创建时的 strip）：自动填名去空白
    item2_id = _create_item(client, token, {"item_type": "frame", "grid_x": 3, "grid_y": 0}).get_json()["data"]["id"]
    with app.app_context():
        note = BrainNote(user_id=1, title="  带空白的笔记  ", content_md="正文")
        db.session.add(note)
        db.session.commit()
        note2_id = note.id
    resp = _link_item(client, token, item2_id, {"link_type": "note", "link_id": note2_id})
    assert resp.status_code == 200
    assert resp.get_json()["data"]["name"] == "带空白的笔记"


def test_link_brain_file(client, token, app):
    """link brain 文件：解析失败 409 PALACE_LINK_UNAVAILABLE；解析成功可链接并自动填名。"""
    item_id = _create_item(client, token, {"item_type": "frame", "grid_x": 2, "grid_y": 0}).get_json()["data"]["id"]
    with app.app_context():
        failed = BrainFile(user_id=1, title="损坏资料.pdf", file_type="pdf", hash="palace-fail", parse_status="failed")
        ok = BrainFile(user_id=1, title="  正常资料.pdf  ", file_type="pdf", hash="palace-ok", parse_status="ok", summary="已解析摘要")
        db.session.add_all([failed, ok])
        db.session.commit()
        failed_id, ok_id = failed.id, ok.id

    resp = _link_item(client, token, item_id, {"link_type": "file", "link_id": failed_id})
    assert resp.status_code == 409
    assert resp.get_json()["error"]["code"] == "PALACE_LINK_UNAVAILABLE"
    assert resp.get_json()["error"]["message"] == "关联文件解析失败，暂不可链接"

    resp = _link_item(client, token, item_id, {"link_type": "file", "link_id": ok_id})
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["link_type"] == "file"
    assert data["link_id"] == ok_id
    assert data["name"] == "正常资料.pdf"

    resp = _review_item(client, token, item_id)
    assert resp.status_code == 200
    review = resp.get_json()["data"]
    assert review["review_count"] == 1
    assert review["content"] == "已解析摘要"


def test_locked_user_401(client, token, app):
    """锁定用户访问 palace 各入口 → 401 UNAUTHORIZED。"""
    room = _get_room(client, token).get_json()["data"]
    item_id = next(i["id"] for i in room["items"] if i["item_type"] == "desk")
    with app.app_context():
        db.session.get(UserAccount, 1).status = "locked"
        db.session.commit()

    calls = [
        _get_room(client, token),
        client.get("/api/v1/palace/items", headers=_headers(token)),
        _create_item(client, token, {"item_type": "box", "grid_x": 5, "grid_y": 5}),
        _patch_item(client, token, item_id, {"name": "x"}),
        _delete_item(client, token, item_id),
        _link_item(client, token, item_id, {"link_type": "wrong", "link_id": 1}),
        _review_item(client, token, item_id),
    ]
    for resp in calls:
        assert resp.status_code == 401
        assert resp.get_json()["error"]["code"] == "UNAUTHORIZED"


def test_link_brain_file_parsing_409(client, token, app):
    """parse_status=parsing 的 BrainFile link/review 均 409 PALACE_LINK_UNAVAILABLE。"""
    item_id = _create_item(client, token, {"item_type": "frame", "grid_x": 2, "grid_y": 0}).get_json()["data"]["id"]
    with app.app_context():
        parsing = BrainFile(user_id=1, title="解析中.pdf", file_type="pdf", hash="palace-parsing", parse_status="parsing")
        db.session.add(parsing)
        db.session.commit()
        parsing_id = parsing.id

    resp = _link_item(client, token, item_id, {"link_type": "file", "link_id": parsing_id})
    assert resp.status_code == 409
    assert resp.get_json()["error"]["code"] == "PALACE_LINK_UNAVAILABLE"
    assert resp.get_json()["error"]["message"] == "关联文件正在解析中，请稍后再试"

    # 手动绑定 parsing 文件后 review → 409
    with app.app_context():
        item = db.session.get(PalaceItem, item_id)
        item.link_type = "file"
        item.link_id = parsing_id
        db.session.commit()
    resp = _review_item(client, token, item_id)
    assert resp.status_code == 409
    assert resp.get_json()["error"]["code"] == "PALACE_LINK_UNAVAILABLE"
    assert resp.get_json()["error"]["message"] == "关联文件正在解析中，请稍后再试"


def test_review_refreshes_updated_at(client, token, app):
    """review 后 updated_at 已被刷新。"""
    item_id = _create_item(client, token, {"item_type": "frame", "grid_x": 2, "grid_y": 0}).get_json()["data"]["id"]
    with app.app_context():
        ok = BrainFile(user_id=1, title="资料.pdf", file_type="pdf", hash="palace-ok-refresh", parse_status="ok", summary="摘要")
        db.session.add(ok)
        db.session.commit()
        ok_id = ok.id
    _link_item(client, token, item_id, {"link_type": "file", "link_id": ok_id})

    # 把 updated_at 回拨到 2020-01-01，让「刷新」可被严格断言
    from datetime import datetime, timezone
    with app.app_context():
        item = db.session.get(PalaceItem, item_id)
        item.updated_at = datetime(2020, 1, 1, tzinfo=timezone.utc)
        db.session.commit()
        before = item.updated_at
    resp = _review_item(client, token, item_id)
    assert resp.status_code == 200
    with app.app_context():
        after = db.session.get(PalaceItem, item_id).updated_at
    assert after > before


def test_link_unlink_explicit(client, token):
    """link_type=none 显式解绑 → 200，link_type=none、link_id=None。"""
    item_id = _create_item(client, token, {"item_type": "frame", "grid_x": 2, "grid_y": 0}).get_json()["data"]["id"]
    resp = _link_item(client, token, item_id, {"link_type": "none", "link_id": None})
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["link_type"] == "none"
    assert data["link_id"] is None


def test_link_unlink_skips_resource_check(client, token, monkeypatch):
    """解绑分支不调用 get_linkable_resource。"""
    from app.modules.palace import service as palace_service
    called = {"n": 0}

    def fake_get_resource(user_id, link_type, link_id):
        called["n"] += 1
        return None

    monkeypatch.setattr(palace_service, "_get_resource", fake_get_resource)
    item_id = _create_item(client, token, {"item_type": "frame", "grid_x": 2, "grid_y": 0}).get_json()["data"]["id"]
    resp = _link_item(client, token, item_id, {"link_type": "none", "link_id": None})
    assert resp.status_code == 200
    assert called["n"] == 0


def test_link_unlink_validation(client, token):
    """解绑 link_id 非 null → 422；绑定类型缺 link_id → 422。"""
    item_id = _create_item(client, token, {"item_type": "frame", "grid_x": 2, "grid_y": 0}).get_json()["data"]["id"]
    assert _link_item(client, token, item_id, {"link_type": "none", "link_id": 3}).status_code == 422
    assert _link_item(client, token, item_id, {"link_type": "wrong", "link_id": None}).status_code == 422


def test_unlink_by_resource_no_commit(client, token, app, monkeypatch):
    """unlink_by_resource 只批量 UPDATE 不 commit；越权返回 0。"""
    from app.modules.palace import service as palace_service
    from app.modules.palace.models import PalaceItem

    item_id = _create_item(client, token, {"item_type": "frame", "grid_x": 2, "grid_y": 0}).get_json()["data"]["id"]
    with app.app_context():
        item = db.session.get(PalaceItem, item_id)
        item.link_type = "wrong"
        item.link_id = 123
        db.session.commit()

    commits = {"n": 0}
    monkeypatch.setattr(db.session, "commit", lambda: commits.__setitem__("n", commits["n"] + 1))
    with app.app_context():
        assert palace_service.unlink_by_resource(1, "wrong", 123) == 1
        assert palace_service.unlink_by_resource(2, "wrong", 123) == 0
    assert commits["n"] == 0


def test_unlink_by_resource_idempotent(client, token, app):
    """跨事务幂等：解绑提交后再次解绑返回 0，且不越权触碰他人物品。"""
    from app.modules.palace import service as palace_service
    from app.modules.palace.models import PalaceItem

    item_id = _create_item(client, token, {"item_type": "frame", "grid_x": 2, "grid_y": 0}).get_json()["data"]["id"]
    with app.app_context():
        item = db.session.get(PalaceItem, item_id)
        item.link_type = "wrong"
        item.link_id = 123
        db.session.commit()

    with app.app_context():
        assert palace_service.unlink_by_resource(1, "wrong", 123) == 1
        db.session.commit()
    with app.app_context():
        assert palace_service.unlink_by_resource(1, "wrong", 123) == 0
        assert palace_service.unlink_by_resource(2, "wrong", 123) == 0
        db.session.commit()


def test_unlink_by_resource_guards_bool_and_illegal_link_type(client, token, app):
    """bool link_id 与非法 link_type 被拦截，白名单内 file/note 正常解绑。"""
    from app.modules.palace import service as palace_service
    from app.modules.palace.models import PalaceItem

    item_id = _create_item(client, token, {"item_type": "frame", "grid_x": 2, "grid_y": 0}).get_json()["data"]["id"]
    with app.app_context():
        item = db.session.get(PalaceItem, item_id)
        item.link_type = "wrong"
        item.link_id = 123
        db.session.commit()

    with app.app_context():
        assert palace_service.unlink_by_resource(1, "wrong", True) == 0
        assert palace_service.unlink_by_resource(1, "none", 123) == 0
        assert palace_service.unlink_by_resource(1, "bogus", 123) == 0
        assert db.session.get(PalaceItem, item_id).link_id == 123  # 未被解绑
        db.session.commit()

    # 白名单内 file/note 正常解绑
    with app.app_context():
        item = db.session.get(PalaceItem, item_id)
        item.link_type = "file"
        item.link_id = 7
        db.session.commit()
    with app.app_context():
        assert palace_service.unlink_by_resource(1, "file", 7) == 1
        db.session.commit()

    with app.app_context():
        item = db.session.get(PalaceItem, item_id)
        item.link_type = "note"
        item.link_id = 8
        db.session.commit()
    with app.app_context():
        assert palace_service.unlink_by_resource(1, "note", 8) == 1
        db.session.commit()


def test_unlink_then_review_409(client, token, app):
    """显式解绑后该物品走 review → 409 PALACE_ITEM_UNLINKED。"""
    from app.modules.palace.models import PalaceItem

    item_id = _create_item(client, token, {"item_type": "frame", "grid_x": 2, "grid_y": 0}).get_json()["data"]["id"]
    # 先绑定一个真实存在的 wrong（避免 404），再解绑
    with app.app_context():
        from app.modules.solve.models import WrongQuestion
        w = WrongQuestion(user_id=1, question_text="1+1=?", question_hash="unlink-h")
        db.session.add(w)
        db.session.commit()
        wid = w.id
    _link_item(client, token, item_id, {"link_type": "wrong", "link_id": wid})

    resp = _link_item(client, token, item_id, {"link_type": "none", "link_id": None})
    assert resp.status_code == 200
    resp = _review_item(client, token, item_id)
    assert resp.status_code == 409
    assert resp.get_json()["error"]["code"] == "PALACE_ITEM_UNLINKED"


# ===== PLS-06 奖励 =====

def _fill_room_to_full(client, token):
    """把房间摆满 20 件普通物品（默认 2 件 + 再摆 18 件）。"""
    occupied = {(0, 0), (1, 0)}
    for x in range(10):
        for y in range(10):
            if len(occupied) >= 20:
                return
            if (x, y) in occupied:
                continue
            assert _create_item(client, token, {"item_type": "box", "grid_x": x, "grid_y": y}).status_code == 201
            occupied.add((x, y))


def _get_rewards(client, token):
    return client.get("/api/v1/palace/rewards", headers=_headers(token))


def test_rewards_empty(client, token, app):
    """无任何达成指标：items=[]，不落日志、不建奖励物品。"""
    resp = _get_rewards(client, token)
    assert resp.status_code == 200
    assert resp.get_json()["data"]["items"] == []
    with app.app_context():
        assert db.session.query(PalaceRewardLog).filter_by(user_id=1).count() == 0
        assert db.session.query(PalaceItem).filter_by(user_id=1, is_reward=True).count() == 0


def test_reward_first_focus_granted(client, token, app):
    """1 条签到 → first_focus granted，奖励物品 lamp/reward_lamp_first。"""
    with app.app_context():
        db.session.add(TimerCheckin(user_id=1, checkin_date=date(2026, 12, 1), streak=1, total_days=1))
        db.session.commit()
    items = _get_rewards(client, token).get_json()["data"]["items"]
    assert len(items) == 1
    it = items[0]
    assert it["achievement_code"] == "first_focus"
    assert it["item_type"] == "lamp"
    assert it["skin_id"] == "reward_lamp_first"
    assert it["status"] == "granted"
    assert it["item_id"] is not None
    assert it["granted_at"] is not None
    with app.app_context():
        rewards = db.session.query(PalaceItem).filter_by(user_id=1, is_reward=True).all()
        assert len(rewards) == 1
        assert rewards[0].item_type == "lamp"


def test_reward_streak_3_granted(client, token, app):
    """max_streak=3 → streak_3 granted（plant/reward_plant_streak3）；first_focus 亦同时达成。"""
    with app.app_context():
        db.session.add(TimerCheckin(user_id=1, checkin_date=date(2026, 12, 1), streak=3, total_days=1))
        db.session.commit()
    items = _get_rewards(client, token).get_json()["data"]["items"]
    it = next(i for i in items if i["achievement_code"] == "streak_3")
    assert it["item_type"] == "plant"
    assert it["skin_id"] == "reward_plant_streak3"
    assert it["status"] == "granted"
    assert it["item_id"] is not None
    assert it["granted_at"] is not None
    with app.app_context():
        assert db.session.query(PalaceItem).filter_by(user_id=1, is_reward=True, item_type="plant").count() == 1


def test_reward_upload_3_files_granted(client, token, app):
    """3 个未删 brain 文件 → upload_3_files granted（box/reward_box_upload3）。"""
    with app.app_context():
        db.session.add_all([
            BrainFile(user_id=1, title="a.pdf", file_type="pdf", hash="f1", parse_status="ok"),
            BrainFile(user_id=1, title="b.pdf", file_type="pdf", hash="f2", parse_status="ok"),
            BrainFile(user_id=1, title="c.pdf", file_type="pdf", hash="f3", parse_status="ok"),
        ])
        db.session.commit()
    items = _get_rewards(client, token).get_json()["data"]["items"]
    assert len(items) == 1
    it = items[0]
    assert it["achievement_code"] == "upload_3_files"
    assert it["item_type"] == "box"
    assert it["skin_id"] == "reward_box_upload3"
    assert it["status"] == "granted"
    assert it["item_id"] is not None
    assert it["granted_at"] is not None


def test_reward_review_5_granted(client, token, app):
    """review_count=5 → review_5 granted（frame/reward_frame_review5）。"""
    item_id = _create_item(client, token, {"item_type": "frame", "grid_x": 2, "grid_y": 0}).get_json()["data"]["id"]
    with app.app_context():
        item = db.session.get(PalaceItem, item_id)
        item.review_count = 5
        db.session.commit()
    items = _get_rewards(client, token).get_json()["data"]["items"]
    assert len(items) == 1
    it = items[0]
    assert it["achievement_code"] == "review_5"
    assert it["item_type"] == "frame"
    assert it["skin_id"] == "reward_frame_review5"
    assert it["status"] == "granted"
    assert it["item_id"] is not None
    assert it["granted_at"] is not None


def test_reward_palace_5_items_granted(client, token, app):
    """房间 5 件物品 → palace_5_items granted（bookshelf/reward_bookshelf_5）。"""
    for i in range(3):
        assert _create_item(client, token, {"item_type": "box", "grid_x": 2 + i, "grid_y": 0}).status_code == 201
    items = _get_rewards(client, token).get_json()["data"]["items"]
    assert len(items) == 1
    it = items[0]
    assert it["achievement_code"] == "palace_5_items"
    assert it["item_type"] == "bookshelf"
    assert it["skin_id"] == "reward_bookshelf_5"
    assert it["status"] == "granted"
    assert it["item_id"] is not None
    assert it["granted_at"] is not None


def test_reward_full_room_pending_slot(client, token, app):
    """满房（20 件）后达成 → pending_slot，不建物品、不报错。"""
    _fill_room_to_full(client, token)
    with app.app_context():
        db.session.add(TimerCheckin(user_id=1, checkin_date=date(2026, 12, 1), streak=1, total_days=1))
        db.session.commit()
    items = _get_rewards(client, token).get_json()["data"]["items"]
    ff = next(i for i in items if i["achievement_code"] == "first_focus")
    assert ff["status"] == "pending_slot"
    assert ff["item_id"] is None
    assert ff["granted_at"] is None
    assert all(i["status"] == "pending_slot" for i in items)
    with app.app_context():
        assert db.session.query(PalaceItem).filter_by(user_id=1).count() == 20
        assert db.session.query(PalaceItem).filter_by(user_id=1, is_reward=True).count() == 0


def test_reward_pending_slot_backfill(client, token, app):
    """pending_slot 后删一件腾空位 → 再次 rewards 升级 granted、回填 item_id/granted_at。"""
    _fill_room_to_full(client, token)
    with app.app_context():
        db.session.add(TimerCheckin(user_id=1, checkin_date=date(2026, 12, 1), streak=1, total_days=1))
        db.session.commit()
    r1 = _get_rewards(client, token).get_json()["data"]["items"]
    ff1 = next(i for i in r1 if i["achievement_code"] == "first_focus")
    assert ff1["status"] == "pending_slot"

    room = _get_room(client, token).get_json()["data"]
    normal = next(i for i in room["items"] if not i["is_reward"])
    assert _delete_item(client, token, normal["id"]).status_code == 200

    r2 = _get_rewards(client, token).get_json()["data"]["items"]
    ff2 = next(i for i in r2 if i["achievement_code"] == "first_focus")
    assert ff2["status"] == "granted"
    assert ff2["item_id"] is not None
    assert ff2["granted_at"] is not None


def test_reward_idempotent(client, token, app):
    """连续两次 rewards：palace_reward_log 该 code 仅一行、奖励物品不重复建。"""
    with app.app_context():
        db.session.add(TimerCheckin(user_id=1, checkin_date=date(2026, 12, 1), streak=1, total_days=1))
        db.session.commit()
    _get_rewards(client, token)
    _get_rewards(client, token)
    with app.app_context():
        assert db.session.query(PalaceRewardLog).filter_by(user_id=1, achievement_code="first_focus").count() == 1
        assert db.session.query(PalaceItem).filter_by(user_id=1, is_reward=True).count() == 1


def test_reward_monotonic(client, token, app):
    """granted 后指标降回未达成，再次 rewards 仍 granted（单调不倒退）。"""
    with app.app_context():
        db.session.add(TimerCheckin(user_id=1, checkin_date=date(2026, 12, 1), streak=1, total_days=1))
        db.session.commit()
    r1 = _get_rewards(client, token).get_json()["data"]["items"]
    assert next(i for i in r1 if i["achievement_code"] == "first_focus")["status"] == "granted"

    with app.app_context():
        db.session.query(TimerCheckin).filter_by(user_id=1).delete()
        db.session.commit()
    r2 = _get_rewards(client, token).get_json()["data"]["items"]
    assert next(i for i in r2 if i["achievement_code"] == "first_focus")["status"] == "granted"


# ===== PLS-07 主题 =====

def test_get_room_themes(client, token):
    """GET /room themes 三套齐全；library 恒解锁；初始 forest/ocean 未解锁。"""
    by_id = {t["id"]: t for t in _get_room(client, token).get_json()["data"]["themes"]}
    assert set(by_id) == {"library", "forest", "ocean"}
    assert by_id["library"]["unlocked"] is True
    assert by_id["library"]["unlock_condition"] == "默认解锁"
    assert by_id["forest"]["unlocked"] is False
    assert by_id["forest"]["unlock_condition"] == "累计打卡 ≥3 天，或宫殿累计复习 ≥5 次"
    assert by_id["ocean"]["unlocked"] is False
    assert by_id["ocean"]["unlock_condition"] == "累计打卡 ≥7 天，或宫殿累计复习 ≥15 次"


def test_theme_forest_unlock(client, token, app):
    """累计打卡 ≥3 → forest 解锁，ocean 仍未解锁。"""
    with app.app_context():
        db.session.add_all([
            TimerCheckin(user_id=1, checkin_date=date(2026, 12, 1), streak=1, total_days=1),
            TimerCheckin(user_id=1, checkin_date=date(2026, 12, 2), streak=2, total_days=2),
            TimerCheckin(user_id=1, checkin_date=date(2026, 12, 3), streak=3, total_days=3),
        ])
        db.session.commit()
    by_id = {t["id"]: t for t in _get_room(client, token).get_json()["data"]["themes"]}
    assert by_id["forest"]["unlocked"] is True
    assert by_id["ocean"]["unlocked"] is False


def test_theme_ocean_unlock(client, token, app):
    """累计打卡 ≥7 → forest 与 ocean 均解锁。"""
    with app.app_context():
        for i in range(1, 8):
            db.session.add(TimerCheckin(user_id=1, checkin_date=date(2026, 12, i), streak=i, total_days=i))
        db.session.commit()
    by_id = {t["id"]: t for t in _get_room(client, token).get_json()["data"]["themes"]}
    assert by_id["forest"]["unlocked"] is True
    assert by_id["ocean"]["unlocked"] is True


def test_theme_update(client, token, app):
    """PATCH /room：非法 422；未解锁 409 且 theme 不变；解锁后切换 200 且回 {room, themes}。"""
    r = client.patch("/api/v1/palace/room", json={"theme": "desert"}, headers=_headers(token))
    assert r.status_code == 422

    r = client.patch("/api/v1/palace/room", json={"theme": "forest"}, headers=_headers(token))
    assert r.status_code == 409
    assert r.get_json()["error"]["code"] == "PALACE_THEME_LOCKED"
    assert _get_room(client, token).get_json()["data"]["room"]["theme"] == "library"

    with app.app_context():
        db.session.add_all([
            TimerCheckin(user_id=1, checkin_date=date(2026, 12, 1), streak=1, total_days=1),
            TimerCheckin(user_id=1, checkin_date=date(2026, 12, 2), streak=2, total_days=2),
            TimerCheckin(user_id=1, checkin_date=date(2026, 12, 3), streak=3, total_days=3),
        ])
        db.session.commit()

    r = client.patch("/api/v1/palace/room", json={"theme": "forest"}, headers=_headers(token))
    assert r.status_code == 200
    data = r.get_json()["data"]
    assert data["room"]["theme"] == "forest"
    assert len(data["themes"]) == 3
    assert _get_room(client, token).get_json()["data"]["room"]["theme"] == "forest"


def test_get_readonly_focus_stats(client, token, app):
    """timer 只读统计：无签到 {0,0}；有签到/连签后数值正确。"""
    from app.modules.timer import service as timer_service
    with app.app_context():
        assert timer_service.get_readonly_focus_stats(1) == {"total_checkin_days": 0, "max_streak": 0}
        db.session.add_all([
            TimerCheckin(user_id=1, checkin_date=date(2026, 12, 1), streak=1, total_days=1),
            TimerCheckin(user_id=1, checkin_date=date(2026, 12, 2), streak=2, total_days=2),
            TimerCheckin(user_id=1, checkin_date=date(2026, 12, 3), streak=3, total_days=3),
        ])
        db.session.commit()
        assert timer_service.get_readonly_focus_stats(1) == {"total_checkin_days": 3, "max_streak": 3}


def test_theme_forest_unlock_persists_after_review_falls(client, token, app):
    """review_5 成就兜底：复习满 5 解锁 forest，删物品使 review_total 回落后 forest 仍解锁可重切。"""
    item_id = _create_item(client, token, {"item_type": "frame", "grid_x": 2, "grid_y": 0}).get_json()["data"]["id"]
    with app.app_context():
        item = db.session.get(PalaceItem, item_id)
        item.review_count = 5
        db.session.commit()
    # 触发 review_5 成就 granted
    _get_rewards(client, token)
    # 切到 forest（review_total=5 >= 5）
    r = client.patch("/api/v1/palace/room", json={"theme": "forest"}, headers=_headers(token))
    assert r.status_code == 200
    # 删除被复习的普通物品，使 review_total 回落
    assert _delete_item(client, token, item_id).status_code == 200
    # GET /room：theme 仍 forest，forest 仍 unlocked
    data = _get_room(client, token).get_json()["data"]
    assert data["room"]["theme"] == "forest"
    by_id = {t["id"]: t for t in data["themes"]}
    assert by_id["forest"]["unlocked"] is True
    # 再次切 forest 不报 409
    assert client.patch("/api/v1/palace/room", json={"theme": "forest"}, headers=_headers(token)).status_code == 200


def test_reward_mixed_19_items_one_granted_one_pending(client, token, app):
    """19 件普通物品 + 1 签到：first_focus granted（占唯一空位），palace_5_items pending_slot。"""
    occupied = {(0, 0), (1, 0)}
    for x in range(10):
        for y in range(10):
            if len(occupied) >= 19:
                break
            if (x, y) in occupied:
                continue
            assert _create_item(client, token, {"item_type": "box", "grid_x": x, "grid_y": y}).status_code == 201
            occupied.add((x, y))
        if len(occupied) >= 19:
            break

    with app.app_context():
        db.session.add(TimerCheckin(user_id=1, checkin_date=date(2026, 12, 1), streak=1, total_days=1))
        db.session.commit()

    items = _get_rewards(client, token).get_json()["data"]["items"]
    by_code = {i["achievement_code"]: i for i in items}
    assert set(by_code) == {"first_focus", "palace_5_items"}
    assert by_code["first_focus"]["status"] == "granted"
    assert by_code["first_focus"]["item_id"] is not None
    assert by_code["first_focus"]["granted_at"] is not None
    assert by_code["palace_5_items"]["status"] == "pending_slot"
    assert by_code["palace_5_items"]["item_id"] is None
    assert by_code["palace_5_items"]["granted_at"] is None

    with app.app_context():
        assert db.session.query(PalaceItem).filter_by(user_id=1).count() == 20
        assert db.session.query(PalaceItem).filter_by(user_id=1, is_reward=True).count() == 1
        logs = db.session.query(PalaceRewardLog).filter_by(user_id=1).all()
        assert len(logs) == 2
        granted = [log for log in logs if log.status == "granted"]
        pending = [log for log in logs if log.status == "pending_slot"]
        assert len(granted) == 1 and granted[0].item_id is not None and granted[0].granted_at is not None
        assert len(pending) == 1 and pending[0].item_id is None and pending[0].granted_at is None


def test_palace_export_user_data(client, token, app):
    from app.modules.palace import service as palace_service
    from app.modules.palace.models import PalaceRoom

    # 有房用户：GET /room 建房后导出
    _get_room(client, token)
    with app.app_context():
        data = palace_service.export_user_data(1)
        assert set(data.keys()) == {"room", "items", "rewards", "truncated"}
        assert data["room"] is not None
        assert data["room"]["theme"] == "library"
        assert len(data["items"]) == 2
        assert data["rewards"] == []
        assert data["truncated"] is False

    # 无房用户：导出不建房、不发奖
    with app.app_context():
        data2 = palace_service.export_user_data(2)
        assert data2["room"] is None
        assert data2["items"] == []
        assert data2["rewards"] == []
        assert db.session.query(PalaceRoom).filter_by(user_id=2).count() == 0
        assert db.session.query(PalaceRewardLog).filter_by(user_id=2).count() == 0
