"""account 服务层：ACC-01 已实现，其余接口待后续 PR 实现（规格书 §1）。"""

import os
import secrets
import time

from sqlalchemy.exc import IntegrityError

from app.common.auth import create_token
from app.common.errors import ApiError
from app.extensions import db
from app.modules.account import repository
from app.modules.account.models import utcnow_naive

OTP_COOLDOWN_SECONDS = 60
OTP_TTL_SECONDS = 300
OTP_MAX_ATTEMPTS = 5


def _is_dev_mode():
    return os.getenv("KARO_ENV", "dev").strip().lower() != "prod"


def send_otp(payload):
    """ACC-01：发送验证码（60 秒限频、6 位数字、TTL 300 秒、dev 回传 dev_code）。"""
    phone = payload["phone"]
    now_ts = time.time()

    existing = repository.get_otp_record(phone)
    if existing is not None and (now_ts - existing["sent_at"]) < OTP_COOLDOWN_SECONDS:
        raise ApiError("OTP_TOO_FREQUENT", "验证码发送过于频繁，请 60 秒后重试", 429)

    code = f"{secrets.randbelow(1_000_000):06d}"
    repository.save_otp_code(phone, code, now_ts, now_ts + OTP_TTL_SECONDS)

    result = {"expires_in": OTP_TTL_SECONDS}
    if _is_dev_mode():
        result["dev_code"] = code
    return result


def login(payload):
    """ACC-01：验证码登录 / 首次自动建档并签发 JWT。"""
    phone = payload["phone"]
    code = payload["code"]
    now_ts = time.time()

    record = repository.get_otp_record(phone)
    if record is None or now_ts > record["expires_at"]:
        if record is not None:
            repository.delete_otp_code(phone)
        raise ApiError("OTP_INVALID", "验证码错误或已过期", 400)

    if not secrets.compare_digest(record["code"], code):
        attempts = repository.increment_otp_attempts(phone)
        if attempts >= OTP_MAX_ATTEMPTS:
            repository.delete_otp_code(phone)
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
            repository.delete_otp_code(phone)
            raise ApiError("UNAUTHORIZED", "账号状态异常，无法登录", 401)
        user.last_login_at = now_dt

    repository.upsert_device(user.id, payload.get("device_id") or "default", payload.get("platform") or "", now_dt)
    db.session.commit()
    repository.delete_otp_code(phone)
    return {"access_token": create_token(user.id), "is_new": is_new, "user": user.to_dict()}

def _get_active_user(user_id):
    user = repository.get_user_by_id(user_id)
    if user is None:
        raise ApiError("NOT_FOUND", "用户不存在", 404)
    if user.status != "active":
        raise ApiError("UNAUTHORIZED", "账号状态异常", 401)
    return user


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
    """ACC-06：画像标签 + 隐私开关。

    实现步骤：
    1. 按 g.user_id 查 user_profile（与 user_account 1:1）。
    2. 把画像 JSON 标签与隐私开关合并为 data。
    3. 未完成问卷时标签返回空数组，并带 questionnaire_version/completed_at。
    """
    raise NotImplementedError("account.get_profile 待实现（ACC-06）")

def update_privacy(user_id, payload):
    """ACC-06：更新隐私偏好。

    实现步骤：
    1. 至少传一个开关，否则 422。
    2. 按 g.user_id 更新 user_profile 的三个布尔列（隐私表按 4 表约束并入 user_profile）。
    3. 返回生效后的 privacy 对象。
    """
    raise NotImplementedError("account.update_privacy 待实现（ACC-06）")

def submit_questionnaire(user_id, payload):
    """ACC-04：提交 / 重测 25 题问卷。

    实现步骤：
    1. 校验 answers 恰好 25 题且选项合法。
    2. 按题号映射到 personality/habits/aesthetic/weakness/emotion_tendency 标签。
    3. 写 user_profile 并更新 questionnaire_version/completed_at；重测保留旧版本。
    """
    raise NotImplementedError("account.submit_questionnaire 待实现（ACC-04）")

def list_devices(user_id):
    """ACC-07：登录设备列表。

    实现步骤：
    1. 按 g.user_id 查登录设备/会话记录（V0.1 可先只返回当前设备）。
    2. 返回 items；后续支持踢下线。
    """
    raise NotImplementedError("account.list_devices 待实现（ACC-07）")
