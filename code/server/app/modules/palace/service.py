"""palace 服务层：PLS-01 房间初始化 / PLS-02 摆放 / PLS-03 链接 / PLS-04 复习 / PLS-05 移动·重命名·删除·列表 / PLS-06 奖励 / PLS-07 主题切换。"""

import logging

from sqlalchemy.exc import IntegrityError

from app.common.errors import ApiError
from app.common.response import iso_utc
from app.extensions import db
from app.modules.account import service as account_service
from app.modules.brain import service as brain_service
from app.modules.palace import repository
from app.modules.palace.models import (
    DEFAULT_ITEMS,
    MAX_INT64,
    MAX_ITEMS,
    REWARD_CATALOG,
    THEME_CATALOG,
    _utcnow,
)
from app.modules.solve import service as solve_service
from app.modules.timer import service as timer_service

logger = logging.getLogger(__name__)

_ALLOWED_UNLINK_LINK_TYPES = ("file", "note", "wrong")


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
    """PLS-01：房间初始化 / 读取（含主题解锁状态）。"""
    account_service.ensure_active_user(user_id)
    room = _ensure_room(user_id)
    items = repository.list_items(user_id)
    metrics = _evaluate_metrics(user_id, room)
    achieved_codes = _achieved_codes(user_id)
    return {
        "room": {"id": room.id, "theme": room.theme, "grid_w": room.grid_w, "grid_h": room.grid_h},
        "items": [item.to_dict() for item in items],
        "themes": _dump_themes(metrics, achieved_codes, room.theme),
    }


def create_item(user_id, payload):
    """PLS-02：摆放物品（目标格被占则按曼哈顿距离就近避让）。"""
    account_service.ensure_active_user(user_id)
    room = _ensure_room(user_id)
    target_x = payload["grid_x"]
    target_y = payload["grid_y"]
    if not (0 <= target_x < room.grid_w) or not (0 <= target_y < room.grid_h):
        raise ApiError("VALIDATION_ERROR", "坐标超出房间边界", 422)

    item_type = payload["item_type"]
    skin_id = payload.get("skin_id") or ""
    z_index = payload.get("z_index", 0)
    name = payload.get("name") or ""

    # 结束 _ensure_room 可能开启的只读事务：让「房间行锁 + 计数 + 插入」落在一个新事务里。
    # MySQL REPEATABLE READ 下，快照在拿到行锁之后的首次普通 SELECT 才建立，count_items 才能读到
    # 并发方已提交的插入，避免 19 件时两请求并发各插一件变 21 件。
    db.session.rollback()

    for _ in range(2):
        # 对已存在的 palace_room 主键行加 Record Lock（非 Gap Lock），同一用户的摆放请求由此串行。
        room = repository.get_room_by_user_for_update(user_id)
        if room is None:
            raise ApiError("NOT_FOUND", "房间不存在", 404)
        if repository.count_items(user_id, room.id) >= MAX_ITEMS:
            db.session.rollback()
            raise ApiError("PALACE_SLOT_LIMIT", "房间物品数量已达上限", 409)

        occupied = repository.occupied_slots(user_id, room.id)
        if (target_x, target_y) in occupied:
            picked = _pick_slot(room, occupied, target_x, target_y)
            if picked is None:
                db.session.rollback()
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
            occupied = repository.occupied_slots(user_id, item.room_id)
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


def _ensure_file_linkable(resource, fail_message):
    """文件类资源非 ok 状态：parsing 提示正在解析，其余（failed 等）用 fail_message。"""
    if resource.get("type") != "file":
        return
    status = resource.get("parse_status")
    if status == "ok":
        return
    if status == "parsing":
        raise ApiError("PALACE_LINK_UNAVAILABLE", "关联文件正在解析中，请稍后再试", 409)
    raise ApiError("PALACE_LINK_UNAVAILABLE", fail_message, 409)


def link_item(user_id, item_id, payload):
    """PLS-03：链接文件 / 笔记 / 错题（重复链接覆盖，不报错）。"""
    account_service.ensure_active_user(user_id)
    item = repository.get_item(user_id, item_id)
    if item is None:
        raise ApiError("NOT_FOUND", "物品不存在", 404)

    link_type = payload["link_type"]
    link_id = payload["link_id"]

    if link_type == "none":
        # 显式解绑：跳过资源归属校验与文件解析检查，直接置未关联状态
        item.link_type = "none"
        item.link_id = None
        db.session.commit()
        return item.to_dict()

    resource = _get_resource(user_id, link_type, link_id)
    if resource is None:
        raise ApiError("NOT_FOUND", "关联内容不存在或无权访问", 404)
    _ensure_file_linkable(resource, "关联文件解析失败，暂不可链接")

    item.link_type = link_type
    item.link_id = link_id
    title = (resource.get("title") or "").strip()
    if not item.name and title:
        item.name = title[:64]

    db.session.commit()
    return item.to_dict()


def unlink_by_resource(user_id, link_type, link_id):
    """跨模块解绑钩子：把该用户名下关联到 (link_type, link_id) 的物品解绑，返回解绑条数。

    只做批量 UPDATE，不 commit / 不 rollback——提交权归调用方（brain/solve 的 delete 在
    「删源 + 解绑」同一事务里 commit）。越权/不存在按 0 条处理，不抛异常。
    """
    if link_type not in _ALLOWED_UNLINK_LINK_TYPES:
        return 0
    if isinstance(link_id, bool) or not isinstance(link_id, int) or link_id <= 0 or link_id > MAX_INT64:
        return 0
    return repository.unlink_items_by_resource(user_id, link_type, link_id)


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
    _ensure_file_linkable(resource, "关联文件解析失败，暂不可复习")

    rowcount = repository.bump_review(item.id, user_id, now)
    if rowcount == 0:
        raise ApiError("NOT_FOUND", "物品不存在", 404)

    # 仍在行锁保护内重读最新值（UPDATE 持 X 锁至提交），提交后不再访问已过期的 ORM 对象，
    # 避免并发删除后 get_item() 返回 None 抛 AttributeError 500。
    db.session.refresh(item)
    review_count = item.review_count
    last_review_at = item.last_review_at
    from app.modules.los import service as los_service
    try:
        los_service.record_event(
            user_id,
            event_name="palace.item_reviewed",
            event_id=f"{item_id}:{review_count}",
            source_module="palace",
            payload={},
            occurred_at=last_review_at,
        )
    except Exception:
        logger.warning("los auto-instrument failed: %s", "palace.item_reviewed", exc_info=True)
    db.session.commit()

    return {
        "item_id": item_id,
        "title": (resource.get("title") or "")[:120],
        "content": (resource.get("content") or "")[:2000],
        "review_count": review_count,
        "last_review_at": iso_utc(last_review_at),
    }


def list_items(user_id):
    """PLS-05：物品管理列表。"""
    account_service.ensure_active_user(user_id)
    _ensure_room(user_id)
    items = repository.list_items(user_id)
    return {"items": [item.to_dict() for item in items]}


def _evaluate_metrics(user_id, room):
    """跨模块只读取数（不写对侧库、不 JOIN 对侧表）：签到/连签、智脑未删文件数、宫殿复习总和、物品数。"""
    timer_stats = timer_service.get_readonly_focus_stats(user_id)
    return {
        "total_checkin_days": timer_stats["total_checkin_days"],
        "max_streak": timer_stats["max_streak"],
        "file_count": brain_service.list_files(user_id, {"page": 1, "page_size": 1})["total"],
        "review_total": repository.review_total(user_id),
        "item_count": repository.count_items(user_id, room.id),
    }


def _achieved_codes(user_id):
    """返回该用户已达成（granted 与 pending_slot 均算）的奖励成就 code 集合。"""
    return {log.achievement_code for log in repository.list_reward_logs(user_id)}


def _theme_unlocked(theme_id, metrics, *, achieved_codes=frozenset(), current_theme=None):
    """按冻结字典判定主题是否解锁：library 恒解锁；当前使用主题恒解锁；forest 有 review_5 成就兜底。"""
    if theme_id == "library":
        return True
    if theme_id == current_theme:
        return True
    if theme_id == "forest":
        return (
            metrics["total_checkin_days"] >= 3
            or metrics["review_total"] >= 5
            or "review_5" in achieved_codes
        )
    if theme_id == "ocean":
        return metrics["total_checkin_days"] >= 7 or metrics["review_total"] >= 15
    return False


def _dump_themes(metrics, achieved_codes, current_theme):
    """主题列表：unlocked 由指标 + 成就兜底实时计算，unlock_condition 原样下发。"""
    return [
        {
            "id": t["id"],
            "name": t["name"],
            "unlocked": _theme_unlocked(t["id"], metrics, achieved_codes=achieved_codes, current_theme=current_theme),
            "unlock_condition": t["unlock_condition"],
        }
        for t in THEME_CATALOG
    ]


def _dump_reward(log, entry):
    """奖励回包元素（7 键）；pending_slot 的 item_id/granted_at 为 null。"""
    return {
        "achievement_code": log.achievement_code,
        "name": entry["name"],
        "item_type": entry["item_type"],
        "skin_id": entry["skin_id"],
        "status": log.status,
        "item_id": log.item_id,
        "granted_at": iso_utc(log.granted_at),
    }


def _place_reward_item(room, entry, occupied):
    """选格并构造奖励物品（is_reward=True），返回 item 或 None（无空位）。"""
    picked = _pick_slot(room, occupied, 0, 0)
    if picked is None:
        return None
    grid_x, grid_y = picked
    occupied.add((grid_x, grid_y))
    item = repository.add_item(room.id, room.user_id, entry["item_type"], grid_x, grid_y, entry["skin_id"], 0, entry["name"])
    item.is_reward = True
    return item


def rewards(user_id):
    """PLS-06：奖励物品列表（懒评估 + 行锁内发放/补发 + 满房 pending_slot）。"""
    account_service.ensure_active_user(user_id)
    _ensure_room(user_id)
    db.session.rollback()
    room = repository.get_room_by_user_for_update(user_id)
    if room is None:
        raise ApiError("NOT_FOUND", "房间不存在", 404)

    metrics = _evaluate_metrics(user_id, room)
    existing = {log.achievement_code: log for log in repository.list_reward_logs(user_id)}
    occupied = repository.occupied_slots(user_id, room.id)
    item_count = metrics["item_count"]
    now = _utcnow()

    items = []
    for entry in REWARD_CATALOG:
        code = entry["code"]
        log = existing.get(code)
        if log is not None:
            # 已有日志：单调不倒退——granted 原样沿用；pending_slot 有空位则补发升级
            if log.status == "pending_slot" and item_count < MAX_ITEMS:
                item = _place_reward_item(room, entry, occupied)
                if item is not None:
                    log.status = "granted"
                    log.item_id = item.id
                    log.granted_at = now
                    item_count += 1
            items.append(_dump_reward(log, entry))
            continue

        # 无日志：按当前指标判定；未达成跳过，达成则按「未满 granted / 满房 pending_slot」落库
        if metrics[entry["metric"]] < entry["threshold"]:
            continue  # 未达成：不写日志、不进回包

        if item_count < MAX_ITEMS:
            item = _place_reward_item(room, entry, occupied)
            if item is not None:
                log = repository.create_reward_log(user_id, code, "granted", item_id=item.id, granted_at=now)
                item_count += 1
            else:
                log = repository.create_reward_log(user_id, code, "pending_slot")
        else:
            log = repository.create_reward_log(user_id, code, "pending_slot")

        items.append(_dump_reward(log, entry))

    db.session.commit()
    return {"items": items}


def update_theme(user_id, payload):
    """PLS-07：主题切换（非法 422 由 Schema 拦截；未解锁 409；成功回 {room, themes}）。"""
    account_service.ensure_active_user(user_id)
    _ensure_room(user_id)
    theme = payload["theme"]
    db.session.rollback()
    room = repository.get_room_by_user_for_update(user_id)
    if room is None:
        raise ApiError("NOT_FOUND", "房间不存在", 404)
    metrics = _evaluate_metrics(user_id, room)
    achieved_codes = _achieved_codes(user_id)
    if not _theme_unlocked(theme, metrics, achieved_codes=achieved_codes, current_theme=room.theme):
        db.session.rollback()
        raise ApiError("PALACE_THEME_LOCKED", "该主题尚未解锁", 409)
    room.theme = theme
    db.session.commit()
    return {
        "room": {"id": room.id, "theme": room.theme, "grid_w": room.grid_w, "grid_h": room.grid_h},
        "themes": _dump_themes(metrics, achieved_codes, theme),
    }


def _dump_export_reward(log):
    """奖励日志导出序列化（ACC-08，原始只读字段，不拼 REWARD_CATALOG）。"""
    return {
        "achievement_code": log.achievement_code,
        "status": log.status,
        "item_id": log.item_id,
        "granted_at": iso_utc(log.granted_at),
        "created_at": iso_utc(log.created_at),
    }


def export_user_data(user_id):
    """ACC-08 只读导出钩子：room + items + rewards + truncated；零写副作用（不建房、不发奖）。"""
    room = repository.get_room_by_user(user_id)
    if room is None:
        return {"room": None, "items": [], "rewards": [], "truncated": False}
    items = repository.list_items(user_id)
    rewards = [_dump_export_reward(log) for log in repository.list_reward_logs(user_id)]
    return {
        "room": {"id": room.id, "theme": room.theme, "grid_w": room.grid_w, "grid_h": room.grid_h},
        "items": [item.to_dict() for item in items],
        "rewards": rewards,
        "truncated": False,
    }
