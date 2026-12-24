"""palace 数据访问层：查询、构造并 add ORM 对象。

约定：
1. 只做数据访问，不写业务；避让/上限/复习规则一律在 service。
2. 事务在 service：本层禁止 commit / rollback。
3. 每个查询必须带 user_id 过滤，禁止跨模块查表。
4. 不抛 ApiError；返回 ORM 对象或标量，禁止把 Query 对象返回出去。
"""

from sqlalchemy import func, update

from app.extensions import db
from app.modules.palace.models import MAX_INT64, PalaceItem, PalaceRewardLog, PalaceRoom


def get_room_by_user(user_id):
    """按 user_id 查 palace_room；无则 None。（PLS-01）"""
    return PalaceRoom.query.filter_by(user_id=user_id).first()


def get_room_by_user_for_update(user_id):
    """按 user_id 查 palace_room 并加行锁（SELECT ... FOR UPDATE）；无则 None。（PLS-02 并发上限）"""
    return PalaceRoom.query.filter_by(user_id=user_id).with_for_update().first()


def create_room(user_id):
    """构造 palace_room 并 add + flush（不 commit）。（PLS-01）"""
    room = PalaceRoom(user_id=user_id)
    db.session.add(room)
    db.session.flush()
    return room


def get_item(user_id, item_id):
    """按 id + user_id 查 palace_item；无则 None。（PLS-05）"""
    if not isinstance(item_id, int) or item_id <= 0 or item_id > MAX_INT64:
        return None
    return PalaceItem.query.filter_by(id=item_id, user_id=user_id).first()


def list_items(user_id):
    """按 user_id 查全部物品，id 升序。（PLS-05）"""
    return PalaceItem.query.filter_by(user_id=user_id).order_by(PalaceItem.id.asc()).all()


def count_items(user_id, room_id):
    """按 user_id + room_id 统计物品数。（PLS-02）"""
    return PalaceItem.query.filter_by(user_id=user_id, room_id=room_id).count()


def occupied_slots(user_id, room_id):
    """返回 user_id + room_id 下已占用的 (grid_x, grid_y) 集合。（PLS-02）"""
    rows = PalaceItem.query.filter_by(user_id=user_id, room_id=room_id).with_entities(PalaceItem.grid_x, PalaceItem.grid_y).all()
    return {(x, y) for x, y in rows}


def add_item(room_id, user_id, item_type, grid_x, grid_y, skin_id, z_index, name):
    """构造 palace_item 并 add + flush（不 commit）。（PLS-02）"""
    item = PalaceItem(
        room_id=room_id,
        user_id=user_id,
        item_type=item_type,
        skin_id=skin_id,
        grid_x=grid_x,
        grid_y=grid_y,
        z_index=z_index,
        name=name,
    )
    db.session.add(item)
    db.session.flush()
    return item


def delete_item(item):
    """删除单条物品（不 commit，不删关联源内容）。（PLS-05）"""
    db.session.delete(item)


def bump_review(item_id, user_id, now):
    """原子累加 review_count 并写 last_review_at / updated_at；返回 rowcount。（PLS-04）"""
    stmt = (
        update(PalaceItem)
        .where(PalaceItem.id == item_id, PalaceItem.user_id == user_id)
        .values(
            review_count=PalaceItem.review_count + 1,
            last_review_at=now,
            updated_at=now,
        )
    )
    result = db.session.execute(stmt, execution_options={"synchronize_session": False})
    return result.rowcount


def unlink_items_by_resource(user_id, link_type, link_id):
    """批量解绑：user_id + link_type + link_id 命中物品置 none/null，返回 rowcount（不 commit）。（PLS-03）"""
    stmt = (
        update(PalaceItem)
        .where(
            PalaceItem.user_id == user_id,
            PalaceItem.link_type == link_type,
            PalaceItem.link_id == link_id,
        )
        .values(link_type="none", link_id=None)
    )
    result = db.session.execute(stmt, execution_options={"synchronize_session": False})
    return result.rowcount


def review_total(user_id):
    """统计 user_id 全部物品 review_count 之和，空结果返回 0。（PLS-06）"""
    return int(
        db.session.query(func.coalesce(func.sum(PalaceItem.review_count), 0))
        .filter(PalaceItem.user_id == user_id)
        .scalar()
        or 0
    )


def list_reward_logs(user_id):
    """按 user_id 查全部奖励日志。（PLS-06）"""
    return PalaceRewardLog.query.filter_by(user_id=user_id).all()


def get_reward_log(user_id, code):
    """按 (user_id, code) 查单条奖励日志；无则 None。（PLS-06）"""
    return PalaceRewardLog.query.filter_by(user_id=user_id, achievement_code=code).first()


def create_reward_log(user_id, code, status, item_id=None, granted_at=None):
    """构造 palace_reward_log 并 add + flush（不 commit）。（PLS-06）"""
    log = PalaceRewardLog(
        user_id=user_id,
        achievement_code=code,
        status=status,
        item_id=item_id,
        granted_at=granted_at,
    )
    db.session.add(log)
    db.session.flush()
    return log
