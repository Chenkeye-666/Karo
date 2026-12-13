"""account 服务层：ACC-01/03/04/05/06/07 全部 8 个端点已实现（规格书 §1）。"""

import secrets
import time

from flask import current_app
from sqlalchemy.exc import IntegrityError

from app.common.auth import create_token
from app.common.errors import ApiError
from app.config import DEV_ENVS
from app.extensions import db
from app.modules.account import repository
from app.modules.account.models import utcnow_naive
from app.modules.account.questionnaire import aggregate_answers, next_questionnaire_version

OTP_COOLDOWN_SECONDS = 60
OTP_TTL_SECONDS = 300
OTP_MAX_ATTEMPTS = 5


def _allow_dev_otp():
    """仅在显式开发环境（或单测开启 ALLOW_DEV_OTP）下回传 dev_code，生产/预发及未知环境一律不返回。"""
    if not current_app.config.get("ALLOW_DEV_OTP", False):
        return False
    if current_app.config.get("TESTING", False):
        return True
    env = str(current_app.config.get("ENV", "")).strip().lower()
    return env in DEV_ENVS


def send_otp(payload):
    """ACC-01：发送验证码（60 秒限频、6 位数字、TTL 300 秒、dev 回传 dev_code）。"""
    phone = payload["phone"]
    now_ts = time.time()
    code = f"{secrets.randbelow(1_000_000):06d}"

    saved = repository.check_and_save_otp(
        phone,
        code,
        now_ts,
        ttl_seconds=OTP_TTL_SECONDS,
        cooldown_seconds=OTP_COOLDOWN_SECONDS,
    )
    if not saved:
        raise ApiError("OTP_TOO_FREQUENT", "验证码发送过于频繁，请 60 秒后重试", 429)

    result = {"expires_in": OTP_TTL_SECONDS}
    if _allow_dev_otp():
        result["dev_code"] = code
    return result


def login(payload):
    """ACC-01：验证码登录 / 首次自动建档并签发 JWT。"""
    phone = payload["phone"]
    code = payload["code"]
    now_ts = time.time()

    if not repository.verify_and_consume_otp(phone, code, now_ts, max_attempts=OTP_MAX_ATTEMPTS):
        raise ApiError("OTP_INVALID", "验证码错误或已过期", 400)

    now_dt = utcnow_naive()
    user = repository.get_user_by_phone(phone)
    is_new = False

    if user is None:
        default_nickname = f"备考同学{phone[-4:]}"
        try:
            user = repository.create_user_with_profile(phone, default_nickname, now_dt)
            is_new = True
        except IntegrityError:
            db.session.rollback()
            user = repository.get_user_by_phone(phone)
            if user is None:
                raise
            is_new = False

    if not is_new:
        if user.status != "active":
            raise ApiError("UNAUTHORIZED", "账号状态异常，无法登录", 401)
        user.last_login_at = now_dt

    device_id = payload.get("device_id") or "default"
    platform = payload.get("platform") or ""
    try:
        with db.session.begin_nested():
            repository.upsert_device(user.id, device_id, platform, now_dt)
    except IntegrityError:
        repository.upsert_device(user.id, device_id, platform, now_dt)

    db.session.commit()
    return {"access_token": create_token(user.id), "is_new": is_new, "user": user.to_dict()}


def _get_active_user(user_id):
    user = repository.get_user_by_id(user_id)
    if user is None:
        raise ApiError("NOT_FOUND", "用户不存在", 404)
    if user.status != "active":
        raise ApiError("UNAUTHORIZED", "账号状态异常", 401)
    return user


def ensure_active_user(user_id: int) -> int:
    """轻量跨模块账号状态校验（仅查 user_account.status == 'active'，不查画像 JSON，不暴露 ORM 对象）。"""
    return _get_active_user(user_id).id


def get_me(user_id):
    """ACC-03：我的账号资料（仅从 JWT 的 g.user_id 读取）。"""
    return _get_active_user(user_id).to_dict()


def update_me(user_id, payload):
    """ACC-03：修改白名单资料字段并返回最新 user。"""
    _get_active_user(user_id)
    user = repository.update_user(user_id, payload, now=utcnow_naive())
    db.session.commit()
    return user.to_dict()


def get_profile(user_id):
    """ACC-06：读取本人画像标签与隐私开关。"""
    _get_active_user(user_id)
    profile = repository.get_profile_by_user(user_id)
    if profile is None:
        try:
            with db.session.begin_nested():
                profile = repository.create_default_profile(user_id)
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            profile = repository.get_profile_by_user(user_id)
            if profile is None:
                raise
    return profile.to_dict()


def update_privacy(user_id, payload):
    """ACC-06：按字段更新隐私开关并只返回隐私块。"""
    _get_active_user(user_id)
    profile = repository.update_privacy(user_id, payload, now=utcnow_naive())
    db.session.commit()
    return profile.privacy_dict()


def submit_questionnaire(user_id, payload):
    """ACC-04 / ACC-05：提交或重测 25 题画像问卷，聚合五类标签并递增版本号。"""
    _get_active_user(user_id)
    aggregated = aggregate_answers(payload["answers"])
    existing = repository.get_profile_by_user(user_id)
    current_version = existing.questionnaire_version if existing is not None else "v0"
    new_version = next_questionnaire_version(current_version, payload.get("questionnaire_version"))

    now = utcnow_naive()
    profile = repository.save_questionnaire(
        user_id=user_id,
        tags=aggregated["tags"],
        version=new_version,
        completed_at=now,
        now=now,
    )
    db.session.commit()
    return {
        **profile.to_dict(),
        "structured": aggregated["structured"],
        "derived_tags": aggregated["derived_tags"],
    }


def list_devices(user_id):
    """ACC-07：本人登录设备列表（按最近活跃倒序）。"""
    _get_active_user(user_id)
    devices = repository.list_devices(user_id)
    return {"items": [device.to_dict() for device in devices]}


def get_portrait_snapshot(user_id):
    """供其他模块（如 twin TWN-01）只读获取用户资料与画像快照（纯 dict，最小化 PII，绝不暴露 ORM 对象）。"""
    user = _get_active_user(user_id)
    profile = repository.get_profile_by_user(user_id)
    user_dict = user.to_dict()
    user_dict.pop("phone", None)
    return {
        "user": user_dict,
        "profile": profile.to_dict() if profile is not None else None,
    }
