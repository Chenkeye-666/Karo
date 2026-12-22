"""palace 记忆宫殿测试：房间初始化、物品摆放/移动/删除、链接/复习。"""

import json

from app.extensions import db
from app.modules.account.models import UserAccount
from app.modules.brain.models import BrainFile, BrainNote
from app.modules.palace.models import PalaceItem
from app.modules.solve.models import WrongQuestion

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
    """link 的错题被删后 review → 404。"""
    item = _create_item(client, token, {"item_type": "frame", "grid_x": 2, "grid_y": 0}).get_json()["data"]
    item_id = item["id"]
    with app.app_context():
        w = WrongQuestion(user_id=1, question_text="1+1=?", answer="2")
        db.session.add(w)
        db.session.commit()
        wid = w.id
    _link_item(client, token, item_id, {"link_type": "wrong", "link_id": wid})
    assert client.delete(f"/api/v1/solve/wrongs/{wid}", headers=_headers(token)).status_code == 200
    assert _review_item(client, token, item_id).status_code == 404


def test_oversized_item_id(client, token):
    """超大 id → 404（不许 500）。"""
    big = 9223372036854775808
    assert _patch_item(client, token, big, {"name": "x"}).status_code == 404
    assert _delete_item(client, token, big).status_code == 404


def test_unimplemented_endpoints_501(client, token):
    """GET /rewards、PATCH /room 仍 501。"""
    assert client.get("/api/v1/palace/rewards", headers=_headers(token)).status_code == 501
    assert client.patch("/api/v1/palace/room", json={"theme": "library"}, headers=_headers(token)).status_code == 501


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
