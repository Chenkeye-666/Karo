"""palace 路由：PLS-01~07 端点已接线（房间/物品/链接/复习/列表/奖励/主题）。"""

from flask import Blueprint, g

from app.common.auth import auth_required
from app.common.errors import get_json_object
from app.common.response import failure, success
from app.modules.palace import service as palace_service
from app.modules.palace.schemas import ItemCreateSchema, ItemLinkSchema, ItemUpdateSchema, ThemeUpdateSchema

bp = Blueprint("palace", __name__, url_prefix="/api/v1/palace")


def _todo(path, func, owner, sprint, spec):
    message = f"palace {path}：负责人 {owner} / Sprint {sprint} / 功能 {func} / 规格书 {spec}"
    return failure("NOT_IMPLEMENTED", message, 501)


@bp.get("/room")
@auth_required
def get_room():
    return success(palace_service.get_room(g.user_id))


@bp.post("/items")
@auth_required
def create_item():
    payload = ItemCreateSchema().load(get_json_object())
    return success(palace_service.create_item(g.user_id, payload), status=201)


@bp.patch("/items/<int:item_id>")
@auth_required
def update_item(item_id):
    payload = ItemUpdateSchema().load(get_json_object())
    return success(palace_service.update_item(g.user_id, item_id, payload))


@bp.delete("/items/<int:item_id>")
@auth_required
def delete_item(item_id):
    return success(palace_service.delete_item(g.user_id, item_id))


@bp.post("/items/<int:item_id>/link")
@auth_required
def link_item(item_id):
    payload = ItemLinkSchema().load(get_json_object())
    return success(palace_service.link_item(g.user_id, item_id, payload))


@bp.post("/items/<int:item_id>/review")
@auth_required
def review_item(item_id):
    return success(palace_service.review_item(g.user_id, item_id))


@bp.get("/items")
@auth_required
def list_items():
    return success(palace_service.list_items(g.user_id))


@bp.get("/rewards")
@auth_required
def list_rewards():
    return success(palace_service.rewards(g.user_id))


@bp.patch("/room")
@auth_required
def update_theme():
    payload = ThemeUpdateSchema().load(get_json_object())
    return success(palace_service.update_theme(g.user_id, payload))
