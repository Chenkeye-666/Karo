"""account 服务层：ACC-01~08 共 14 个端点已全部实现（规格书 §1）。"""

from datetime import timedelta, timezone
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
from app.common.response import iso_utc
from app.config import DEV_ENVS
from app.extensions import db
from app.modules.account import repository
from app.modules.account.models import utcnow_naive
from app.modules.account.questionnaire import aggregate_answers, next_questionnaire_version
from app.modules.account.schemas import ACCOUNT_EXPORT_MODULES

logger = logging.getLogger(__name__)

OTP_COOLDOWN_SECONDS = 60
OTP_TTL_SECONDS = 300
OTP_MAX_ATTEMPTS = 5
WECHAT_PROVIDER = "wechat"
WECHAT_MAX_OPENID_LEN = 64
DELETE_COOLING_OFF_DAYS = 7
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


def _to_utc_naive_ms(dt=None):
    base = utcnow_naive() if dt is None else (dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo is not None else dt)
    return base.replace(microsecond=(base.microsecond // 1000) * 1000)


def _collect_module_export(user_id: int, module_name: str, user) -> tuple[dict, dict, bool]:
    """按模块收集只读导出快照，返回 (data_dict, count_summary, is_pending_hook)；绝不触发跨模块写副作用。"""
    if module_name == "account":
        profile = repository.get_profile_by_user(user_id)
        devices = repository.list_devices(user_id)
        oauths = repository.list_oauth_bindings(user_id)
        data = {
            "user": user.to_dict(),
            "profile": profile.to_dict() if profile is not None else None,
            "devices": [d.to_dict() for d in devices],
            # 脱敏：仅导出绑定渠道与绑定时间，绝不暴露第三方 openid / unionid 原始凭据
            "oauth_providers": [
                {"provider": o.provider, "created_at": iso_utc(o.created_at)}
                for o in oauths
            ],
        }
        return data, {"devices": len(devices), "oauth_providers": len(oauths)}, False

    if module_name == "twin":
        from app.modules.twin import service as twin_service

        data = twin_service.export_user_data(user_id)
        counts = {
            "messages": len(data.get("messages") or []),
            "memories": len(data.get("memories") or []),
            "notifications": len(data.get("notifications") or []),
        }
        return data, counts, False

    if module_name == "brain":
        from app.modules.brain import service as brain_service

        data = brain_service.export_user_data(user_id)
        counts = {
            "files": len(data.get("files") or []),
            "notes": len(data.get("notes") or []),
            "diaries": len(data.get("diaries") or []),
            "flashcards": len(data.get("flashcards") or []),
        }
        return data, counts, False

    if module_name == "solve":
        from app.modules.solve import service as solve_service

        export_fn = getattr(solve_service, "export_user_data", None)
        if callable(export_fn):
            data = export_fn(user_id)
        else:
            max_items = 500
            page_size = 50

            def _paginate(fn):
                collected = []
                total = 0
                page = 1
                while len(collected) < max_items:
                    res = fn(user_id, {"page": page, "page_size": page_size}) or {}
                    batch = res.get("items") or []
                    total = int(res.get("total") or len(batch))
                    if not batch:
                        break
                    collected.extend(batch[: max_items - len(collected)])
                    if len(collected) >= total or len(batch) < page_size:
                        break
                    page += 1
                return collected, total > len(collected)

            wrongs, wrongs_trunc = _paginate(solve_service.list_wrongs)
            sessions, sessions_trunc = (
                _paginate(solve_service.list_sessions)
                if callable(getattr(solve_service, "list_sessions", None))
                else ([], False)
            )
            data = {
                "sessions": sessions,
                "wrongs": wrongs,
                "truncated": wrongs_trunc or sessions_trunc,
            }
        counts = {k: len(v) for k, v in data.items() if isinstance(v, list)}
        return data, counts, False

    if module_name in ("timer", "palace"):
        if module_name == "timer":
            from app.modules.timer import service as mod_service
        else:
            from app.modules.palace import service as mod_service
        export_fn = getattr(mod_service, "export_user_data", None)
        if callable(export_fn):
            data = export_fn(user_id)
            counts = {k: len(v) for k, v in data.items() if isinstance(v, list)}
            return data, counts, False
        return {"status": "pending_module_hook"}, {}, True

    return {}, {}, True


def create_data_export(user_id: int, payload: dict) -> dict:
    """ACC-08：发起本人学习数据打包导出（支持指定模块；DB result_summary 仅存脱敏统计元信息）。"""
    user = _get_active_user(user_id)
    modules = list(payload.get("include_modules") or ACCOUNT_EXPORT_MODULES)
    fmt = payload.get("format") or "json"
    now = _to_utc_naive_ms()

    export_modules = {}
    counts = {}
    pending_modules = []
    for mod in modules:
        mod_data, mod_counts, is_pending = _collect_module_export(user_id, mod, user)
        export_modules[mod] = mod_data
        if mod_counts:
            counts[mod] = mod_counts
        if is_pending:
            pending_modules.append(mod)

    truncated_modules = [
        mod for mod, mod_data in export_modules.items() if isinstance(mod_data, dict) and mod_data.get("truncated") is True
    ]
    summary = {
        "format": fmt,
        "modules": modules,
        "counts": counts,
        "pending_modules": pending_modules,
        "truncated_modules": truncated_modules,
    }
    try:
        req = repository.create_data_subject_request(
            user_id,
            request_type="export",
            status="ready",
            completed_at=now,
            result_summary=summary,
            now=now,
        )
        req_dict = req.to_dict()
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return {
        "request": req_dict,
        "export_data": {
            "format": fmt,
            "generated_at": iso_utc(now),
            "modules": export_modules,
        },
    }


def list_data_requests(user_id: int, params: dict) -> dict:
    """ACC-08：分页查询本人数据导出与冷静期注销申请记录。"""
    _get_active_user(user_id)
    items, total = repository.list_data_subject_requests(
        user_id,
        request_type=params.get("request_type"),
        page=params["page"],
        page_size=params["page_size"],
    )
    return {
        "items": [item.to_dict() for item in items],
        "total": total,
        "page": params["page"],
    }


def create_delete_request(user_id: int, payload: dict, *, now_utc=None) -> dict:
    """ACC-08：发起 7 天冷静期注销申请（锁 user_account 防并发重复提交，冷静期内仍允许登录导出与撤回）。"""
    _get_active_user(user_id)
    now = _to_utc_naive_ms(now_utc)
    scheduled_at = now + timedelta(days=DELETE_COOLING_OFF_DAYS)

    try:
        locked_user = repository.get_user_by_id(user_id, for_update=True)
        if locked_user is None:
            db.session.rollback()
            raise ApiError("NOT_FOUND", "用户不存在", 404)
        if locked_user.status != "active":
            db.session.rollback()
            raise ApiError("UNAUTHORIZED", "账号状态异常", 401)

        existing = repository.get_active_delete_request(user_id, for_update=True)
        if existing is not None:
            db.session.rollback()
            raise ApiError("ACCOUNT_REQUEST_CONFLICT", "已有生效中的注销冷静期申请，无需重复发起", 409)

        req = repository.create_data_subject_request(
            user_id,
            request_type="delete",
            status="cooling_off",
            reason=payload.get("reason") or "",
            scheduled_at=scheduled_at,
            result_summary={"cooling_off_days": DELETE_COOLING_OFF_DAYS},
            now=now,
        )
        result = req.to_dict()
        db.session.commit()
    except ApiError:
        raise
    except Exception:
        db.session.rollback()
        raise
    return result


def cancel_delete_request(user_id: int, payload: dict, *, now_utc=None) -> dict:
    """ACC-08：冷静期内撤回生效中的账号注销申请（无生效申请返回 409 ACCOUNT_REQUEST_CONFLICT）。"""
    _get_active_user(user_id)
    now = _to_utc_naive_ms(now_utc)
    cancel_reason = payload.get("reason") or ""

    try:
        locked_user = repository.get_user_by_id(user_id, for_update=True)
        if locked_user is None:
            db.session.rollback()
            raise ApiError("NOT_FOUND", "用户不存在", 404)
        if locked_user.status != "active":
            db.session.rollback()
            raise ApiError("UNAUTHORIZED", "账号状态异常", 401)

        active_req = repository.get_active_delete_request(user_id, for_update=True)
        if active_req is None:
            db.session.rollback()
            raise ApiError("ACCOUNT_REQUEST_CONFLICT", "当前没有可撤回的注销申请", 409)
        if active_req.scheduled_at is not None and active_req.scheduled_at <= now:
            db.session.rollback()
            raise ApiError("ACCOUNT_REQUEST_CONFLICT", "注销冷静期已结束，无法撤回申请", 409)

        summary = dict(active_req.result_summary) if isinstance(active_req.result_summary, dict) else {}
        if cancel_reason:
            summary["cancel_reason"] = cancel_reason
        active_req.status = "cancelled"
        active_req.cancelled_at = now
        active_req.result_summary = summary
        active_req.updated_at = now
        db.session.flush()
        result = active_req.to_dict()
        db.session.commit()
    except ApiError:
        raise
    except Exception:
        db.session.rollback()
        raise
    return result
