"""palace 服务层：PLS-01 房间初始化 / PLS-02 摆放 / PLS-03 链接 / PLS-04 复习 / PLS-05 移动·重命名·删除·列表。

rewards（PLS-06）与 update_theme（PLS-07）仍抛 NotImplementedError，由全局 handler 转 501。
"""

from sqlalchemy.exc import IntegrityError

from app.common.errors import ApiError
from app.common.response import iso_utc
from app.extensions import db
from app.modules.account import service as account_service
from app.modules.brain import service as brain_service
from app.modules.palace import repository
from app.modules.palace.models import DEFAULT_ITEMS, MAX_ITEMS, _utcnow
from app.modules.solve import service as solve_service


def _ensure_room(user_id):
    """唯一房间初始化入口：不存在则建默认房间 + 2 件默认物品，一次 commit。（PLS-01）"""
    room = repository.get_room_by_user(user_id)
    if room is not None:
        return room
    try:
        room = repository.create_room(user_id)
        for item_type, grid_x, grid_y, z_index in DEFAULT_ITEMS:
            repository.add_item(room.id, user_id, item_type, grid_x, grid_y, "", z_index, "")
        db.session.commit()
        return room
    except IntegrityError:
        db.session.rollback()
        room = repository.get_room_by_user(user_id)
        if room is None:
            raise
        return room


def _pick_slot(room, occupied, target_x, target_y):
    """在未占用格中选曼哈顿距离最小者（同距优先 grid_y 小、再 grid_x 小）；无空位返回 None。"""
    candidates = [
        (x, y)
        for x in range(room.grid_w)
        for y in range(room.grid_h)
        if (x, y) not in occupied
    ]
    if not candidates:
        return None
    return min(candidates, key=lambda p: (abs(p[0] - target_x) + abs(p[1] - target_y), p[1], p[0]))


def _get_resource(user_id, link_type, link_id):
    """按 link_type 走 brain/solve 的 get_linkable_resource；非法/不存在/越权返回 None。"""
    if link_type in ("file", "note"):
        return brain_service.get_linkable_resource(user_id, link_type, link_id)
    return solve_service.get_linkable_resource(user_id, link_type, link_id)


def get_room(user_id):
    """PLS-01：房间初始化 / 读取。"""
    account_service.ensure_active_user(user_id)
    room = _ensure_room(user_id)
    items = repository.list_items(user_id)
    return {
        "room": {"id": room.id, "theme": room.theme, "grid_w": room.grid_w, "grid_h": room.grid_h},
        "items": [item.to_dict() for item in items],
    }


def create_item(user_id, payload):
    """PLS-02：摆放物品（目标格被占则按曼哈顿距离就近避让）。"""
    account_service.ensure_active_user(user_id)
    room = _ensure_room(user_id)
    target_x = payload["grid_x"]
    target_y = payload["grid_y"]
    if not (0 <= target_x < room.grid_w) or not (0 <= target_y < room.grid_h):
        raise ApiError("VALIDATION_ERROR", "坐标超出房间边界", 422)

    if repository.count_items(room.id) >= MAX_ITEMS:
        raise ApiError("PALACE_SLOT_LIMIT", "房间物品数量已达上限", 409)

    item_type = payload["item_type"]
    skin_id = payload.get("skin_id") or ""
    z_index = payload.get("z_index", 0)
    name = payload.get("name") or ""

    for _ in range(2):
        occupied = repository.occupied_slots(room.id)
        if (target_x, target_y) in occupied:
            picked = _pick_slot(room, occupied, target_x, target_y)
            if picked is None:
                raise ApiError("PALACE_SLOT_LIMIT", "房间已无空位", 409)
            grid_x, grid_y = picked
        else:
            grid_x, grid_y = target_x, target_y
        try:
            item = repository.add_item(room.id, user_id, item_type, grid_x, grid_y, skin_id, z_index, name)
            db.session.commit()
            return item.to_dict()
        except IntegrityError:
            db.session.rollback()
    raise ApiError("PALACE_SLOT_OCCUPIED", "目标网格已被占用", 409)


def update_item(user_id, item_id, payload):
    """PLS-05：移动 / 重命名物品。"""
    account_service.ensure_active_user(user_id)
    item = repository.get_item(user_id, item_id)
    if item is None:
        raise ApiError("NOT_FOUND", "物品不存在", 404)

    if payload.get("name") is not None:
        item.name = payload["name"]

    has_x = payload.get("grid_x") is not None
    has_y = payload.get("grid_y") is not None
    if has_x and has_y:
        room = repository.get_room_by_user(user_id)
        grid_x = payload["grid_x"]
        grid_y = payload["grid_y"]
        if not (0 <= grid_x < room.grid_w) or not (0 <= grid_y < room.grid_h):
            raise ApiError("VALIDATION_ERROR", "坐标超出房间边界", 422)
        if (grid_x, grid_y) != (item.grid_x, item.grid_y):
            occupied = repository.occupied_slots(item.room_id)
            if (grid_x, grid_y) in occupied:
                raise ApiError("PALACE_SLOT_OCCUPIED", "目标网格已被占用", 409)
        item.grid_x = grid_x
        item.grid_y = grid_y

    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise ApiError("PALACE_SLOT_OCCUPIED", "目标网格已被占用", 409)
    return item.to_dict()


def delete_item(user_id, item_id):
    """PLS-05：删除物品（不删关联源内容）。"""
    account_service.ensure_active_user(user_id)
    item = repository.get_item(user_id, item_id)
    if item is None:
        raise ApiError("NOT_FOUND", "物品不存在", 404)
    if item.is_reward:
        raise ApiError("PALACE_REWARD_LOCKED", "奖励物品不可删除", 409)
    repository.delete_item(item)
    db.session.commit()
    return {}


def link_item(user_id, item_id, payload):
    """PLS-03：链接文件 / 笔记 / 错题（重复链接覆盖，不报错）。"""
    account_service.ensure_active_user(user_id)
    item = repository.get_item(user_id, item_id)
    if item is None:
        raise ApiError("NOT_FOUND", "物品不存在", 404)

    link_type = payload["link_type"]
    link_id = payload["link_id"]
    resource = _get_resource(user_id, link_type, link_id)
    if resource is None:
        raise ApiError("NOT_FOUND", "关联内容不存在或无权访问", 404)
    if resource.get("type") == "file" and resource.get("parse_status") == "failed":
        raise ApiError("PALACE_LINK_UNAVAILABLE", "关联文件解析失败，暂不可链接", 409)

    item.link_type = link_type
    item.link_id = link_id
    if not item.name and resource.get("title"):
        item.name = resource["title"][:64]

    db.session.commit()
    return item.to_dict()


def review_item(user_id, item_id):
    """PLS-04：点击复习并记录（原子累加 review_count）。"""
    account_service.ensure_active_user(user_id)
    now = _utcnow()
    item = repository.get_item(user_id, item_id)
    if item is None:
        raise ApiError("NOT_FOUND", "物品不存在", 404)
    if item.link_type == "none" or item.link_id is None:
        raise ApiError("PALACE_ITEM_UNLINKED", "物品尚未关联资料，无法复习", 409)

    resource = _get_resource(user_id, item.link_type, item.link_id)
    if resource is None:
        raise ApiError("NOT_FOUND", "关联内容不存在或无权访问", 404)
    if resource.get("type") == "file" and resource.get("parse_status") == "failed":
        raise ApiError("PALACE_LINK_UNAVAILABLE", "关联文件解析失败，暂不可复习", 409)

    rowcount = repository.bump_review(item.id, user_id, now)
    if rowcount == 0:
        raise ApiError("NOT_FOUND", "物品不存在", 404)
    db.session.commit()

    item = repository.get_item(user_id, item_id)
    return {
        "item_id": item.id,
        "title": (resource.get("title") or "")[:120],
        "content": (resource.get("content") or "")[:2000],
        "review_count": item.review_count,
        "last_review_at": iso_utc(item.last_review_at),
    }


def list_items(user_id):
    """PLS-05：物品管理列表。"""
    account_service.ensure_active_user(user_id)
    _ensure_room(user_id)
    items = repository.list_items(user_id)
    return {"items": [item.to_dict() for item in items]}


def rewards(user_id):
    """PLS-06：奖励物品列表（后续版本）。"""
    raise NotImplementedError("palace.rewards 待实现（PLS-06）")


def update_theme(user_id, payload):
    """PLS-07：主题切换（后续版本）。"""
    raise NotImplementedError("palace.update_theme 待实现（PLS-07）")
