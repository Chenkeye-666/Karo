"""account 服务层：ACC-01/02/03/04/05/06/07 共 10 个端点已全部实现（规格书 §1）。"""

import hashlib
import http.client
import json
import logging
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

from flask import current_app, g, has_request_context
from sqlalchemy.exc import IntegrityError

from app.common.auth import create_token
from app.common.errors import ApiError
from app.config import DEV_ENVS
from app.extensions import db
from app.modules.account import repository
from app.modules.account.models import utcnow_naive
from app.modules.account.questionnaire import aggregate_answers, next_questionnaire_version

logger = logging.getLogger(__name__)

OTP_COOLDOWN_SECONDS = 60
OTP_TTL_SECONDS = 300
OTP_MAX_ATTEMPTS = 5
WECHAT_PROVIDER = "wechat"
WECHAT_MAX_OPENID_LEN = 64
MAX_INT64 = (1 << 63) - 1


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
            device = repository.upsert_device(user.id, device_id, platform, now_dt)
    except IntegrityError:
        device = repository.upsert_device(user.id, device_id, platform, now_dt, for_update=True)

    db.session.commit()
    token = create_token(
        user.id,
        device_pk=device.id,
        device_token_version=int(device.token_version or 1),
    )
    return {"access_token": token, "is_new": is_new, "user": user.to_dict()}


def _allow_mock_wechat_login() -> bool:
    """仅显式开发环境（或单测）允许无 WX_APPID/WX_APPSECRET 时走确定性本地 mock，生产一律禁止。"""
    if not current_app.config.get("ALLOW_MOCK_WECHAT_LOGIN", False):
        return False
    if current_app.config.get("TESTING", False):
        return True
    env = str(current_app.config.get("ENV", "")).strip().lower()
    return env in DEV_ENVS


def _exchange_wechat_code(code: str) -> tuple[str, str]:
    """调用微信小程序 jscode2session 将临时 code 换为 (openid, unionid)；任意失败抛 502 WECHAT_AUTH_FAILED。"""
    appid = str(current_app.config.get("WX_APPID") or "").strip()
    secret = str(current_app.config.get("WX_APPSECRET") or "").strip()

    if not appid or not secret:
        if _allow_mock_wechat_login():
            digest = hashlib.sha256(code.encode("utf-8")).hexdigest()[:24]
            return f"wx_dev_{digest}", ""
        raise ApiError("WECHAT_AUTH_FAILED", "微信登录服务未配置", 502)

    base_url = str(current_app.config.get("WX_API_BASE_URL") or "https://api.weixin.qq.com").strip().rstrip("/")
    if not base_url.startswith(("http://", "https://")):
        raise ApiError("WECHAT_AUTH_FAILED", "微信登录服务地址配置非法", 502)

    timeout = float(current_app.config.get("WX_TIMEOUT_SECONDS", 8))
    query = urllib.parse.urlencode(
        {
            "appid": appid,
            "secret": secret,
            "js_code": code,
            "grant_type": "authorization_code",
        }
    )
    req = urllib.request.Request(f"{base_url}/sns/jscode2session?{query}", method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw_body = resp.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
        # 日志绝不打印请求 URL（含 secret），仅记录异常类型
        logger.warning("wechat jscode2session network error: %s", type(exc).__name__)
        raise ApiError("WECHAT_AUTH_FAILED", "微信登录服务暂时不可用，请重试", 502) from None

    try:
        data = json.loads(raw_body)
    except ValueError:
        logger.warning("wechat jscode2session returned invalid JSON")
        raise ApiError("WECHAT_AUTH_FAILED", "微信登录响应异常，请重试", 502) from None

    if not isinstance(data, dict):
        raise ApiError("WECHAT_AUTH_FAILED", "微信登录响应异常，请重试", 502)

    errcode = data.get("errcode")
    if errcode is not None and (isinstance(errcode, bool) or errcode != 0):
        logger.warning("wechat jscode2session rejected: errcode=%s", errcode)
        raise ApiError("WECHAT_AUTH_FAILED", "微信登录凭证无效或已过期，请重试", 502)

    raw_openid = data.get("openid")
    openid = raw_openid.strip() if isinstance(raw_openid, str) else ""
    if not openid or len(openid) > WECHAT_MAX_OPENID_LEN:
        raise ApiError("WECHAT_AUTH_FAILED", "微信登录响应缺少有效用户标识", 502)

    raw_unionid = data.get("unionid")
    unionid = raw_unionid.strip()[:WECHAT_MAX_OPENID_LEN] if isinstance(raw_unionid, str) else ""
    return openid, unionid


def wechat_login(payload):
    """ACC-02：个人主体微信小程序登录（wx.login + jscode2session openid 建档/登录并签发 JWT）。"""
    code = payload["code"]
    openid, unionid = _exchange_wechat_code(code)

    now_dt = utcnow_naive()
    oauth = repository.get_oauth(WECHAT_PROVIDER, openid)
    is_new = False

    if oauth is None:
        suffix = hashlib.sha256(openid.encode("utf-8")).hexdigest()[:4].upper()
        default_nickname = f"微信同学{suffix}"
        try:
            user, oauth = repository.create_oauth_user_with_profile(
                WECHAT_PROVIDER, openid, unionid, default_nickname, now_dt
            )
            is_new = True
        except IntegrityError:
            # 并发双击登录撞唯一键：整事务回滚清理未提交的孤儿 user_account / user_profile 后重查
            db.session.rollback()
            oauth = repository.get_oauth(WECHAT_PROVIDER, openid)
            if oauth is None:
                raise
            user = repository.get_user_by_id(oauth.user_id)
            if user is None:
                raise ApiError("WECHAT_AUTH_FAILED", "微信账号状态异常，请重试", 502) from None
            is_new = False
    else:
        user = repository.get_user_by_id(oauth.user_id)
        if user is None:
            raise ApiError("UNAUTHORIZED", "账号状态异常，无法登录", 401)

    if not is_new:
        if user.status != "active":
            raise ApiError("UNAUTHORIZED", "账号状态异常，无法登录", 401)
        user.last_login_at = now_dt
        if unionid and oauth.unionid != unionid:
            oauth.unionid = unionid
            oauth.updated_at = now_dt

    device_id = payload.get("device_id") or "default"
    platform = payload.get("platform") or "wechat"
    try:
        with db.session.begin_nested():
            device = repository.upsert_device(user.id, device_id, platform, now_dt)
    except IntegrityError:
        device = repository.upsert_device(user.id, device_id, platform, now_dt, for_update=True)

    db.session.commit()
    token = create_token(
        user.id,
        device_pk=device.id,
        device_token_version=int(device.token_version or 1),
    )
    return {"access_token": token, "is_new": is_new, "user": user.to_dict()}


def _get_active_user(user_id):
    user = repository.get_user_by_id(user_id)
    if user is None:
        raise ApiError("NOT_FOUND", "用户不存在", 404)
    if user.status != "active":
        raise ApiError("UNAUTHORIZED", "账号状态异常", 401)
    if has_request_context() and getattr(g, "user_id", None) == user_id:
        device_pk = getattr(g, "device_pk", None)
        if device_pk is not None:
            if device_pk > MAX_INT64:
                raise ApiError("UNAUTHORIZED", "登录态已失效，请重新登录", 401)
            device = repository.get_device_by_id(user_id, device_pk)
            token_ver = getattr(g, "device_token_version", None)
            if (
                device is None
                or device.revoked_at is not None
                or (token_ver is not None and int(device.token_version or 1) != int(token_ver))
            ):
                raise ApiError("UNAUTHORIZED", "登录态已失效，请重新登录", 401)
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


def revoke_device(user_id: int, device_id: int) -> dict:
    """ACC-07：下线本人指定登录设备，置 revoked_at 并递增 token_version 吊销对应 JWT。"""
    _get_active_user(user_id)
    if device_id <= 0 or device_id > MAX_INT64:
        raise ApiError("NOT_FOUND", "设备不存在", 404)
    if not repository.revoke_device(user_id, device_id, utcnow_naive()):
        raise ApiError("NOT_FOUND", "设备不存在", 404)
    db.session.commit()
    return {}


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
