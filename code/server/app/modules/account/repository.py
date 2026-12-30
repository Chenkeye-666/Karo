"""account 数据访问层：每个查询必须带 user_id 过滤（登录查手机号例外）；禁止跨模块查表；事务在 service 层提交。"""

import secrets
import threading

from sqlalchemy import func

from app.extensions import db
from app.modules.account.models import DataSubjectRequest, UserAccount, UserDevice, UserOAuth, UserProfile, utcnow_naive

# V0.1 暂不落库：进程内线程安全内存保存验证码与发送冷却（多 worker / 生产上线前替换为短信通道 + Redis）
_OTP_LOCK = threading.Lock()
_OTP_STORE = {}
_OTP_COOLDOWN_STORE = {}
_OTP_MAX_ENTRIES = 10_000


def _prune_otp_stores_locked(now_ts, cooldown_seconds=60):
    expired_codes = [p for p, rec in _OTP_STORE.items() if now_ts > rec["expires_at"]]
    for p in expired_codes:
        _OTP_STORE.pop(p, None)

    expired_cd = [p for p, ts in _OTP_COOLDOWN_STORE.items() if (now_ts - ts) >= cooldown_seconds]
    for p in expired_cd:
        _OTP_COOLDOWN_STORE.pop(p, None)

    # 极端防刷兜底：防止匿名高频遍历随机手机号无限撑爆进程内存
    if len(_OTP_STORE) > _OTP_MAX_ENTRIES:
        oldest = sorted(_OTP_STORE.items(), key=lambda kv: kv[1]["sent_at"])[: len(_OTP_STORE) - _OTP_MAX_ENTRIES]
        for p, _ in oldest:
            _OTP_STORE.pop(p, None)
    if len(_OTP_COOLDOWN_STORE) > _OTP_MAX_ENTRIES:
        oldest_cd = sorted(_OTP_COOLDOWN_STORE.items(), key=lambda kv: kv[1])[
            : len(_OTP_COOLDOWN_STORE) - _OTP_MAX_ENTRIES
        ]
        for p, _ in oldest_cd:
            _OTP_COOLDOWN_STORE.pop(p, None)


def clear_otp_store():
    with _OTP_LOCK:
        _OTP_STORE.clear()
        _OTP_COOLDOWN_STORE.clear()


def get_otp_record(phone):
    with _OTP_LOCK:
        rec = _OTP_STORE.get(phone)
        return dict(rec) if rec is not None else None


def save_otp_code(phone, code, sent_at, expires_at):
    """保存 6 位验证码及时间戳（暂不落库）。（ACC-01）"""
    with _OTP_LOCK:
        _OTP_STORE[phone] = {"code": code, "sent_at": sent_at, "expires_at": expires_at, "attempts": 0}
        _OTP_COOLDOWN_STORE[phone] = sent_at


def check_and_save_otp(phone, code, now_ts, ttl_seconds, cooldown_seconds):
    """原子校验 60 秒发送冷却并写入验证码；冷却期内返回 False，否则返回 True。"""
    with _OTP_LOCK:
        _prune_otp_stores_locked(now_ts, cooldown_seconds=cooldown_seconds)
        last_sent = _OTP_COOLDOWN_STORE.get(phone)
        if last_sent is not None and (now_ts - last_sent) < cooldown_seconds:
            return False
        _OTP_STORE[phone] = {
            "code": code,
            "sent_at": now_ts,
            "expires_at": now_ts + ttl_seconds,
            "attempts": 0,
        }
        _OTP_COOLDOWN_STORE[phone] = now_ts
        return True


def verify_and_consume_otp(phone, code, now_ts, max_attempts):
    """原子校验并一次性消费验证码（保留发送冷却记录，防止通过 5 次错码或登录后绕过 60 秒限频）。"""
    with _OTP_LOCK:
        record = _OTP_STORE.get(phone)
        if record is None or now_ts > record["expires_at"]:
            _OTP_STORE.pop(phone, None)
            return False
        if not secrets.compare_digest(record["code"], code):
            record["attempts"] += 1
            if record["attempts"] >= max_attempts:
                _OTP_STORE.pop(phone, None)
            return False
        # 校验通过即立即消费，消除并发登录重放窗口
        _OTP_STORE.pop(phone, None)
        return True


def increment_otp_attempts(phone):
    with _OTP_LOCK:
        record = _OTP_STORE.get(phone)
        if record is None:
            return 0
        record["attempts"] += 1
        return record["attempts"]


def delete_otp_code(phone):
    with _OTP_LOCK:
        _OTP_STORE.pop(phone, None)


def get_user_by_phone(phone):
    """查 user_account.phone（唯一索引）；登录入口，无需 user_id 过滤；空值直接返回 None 防止误命中 NULL。（ACC-01）"""
    if not phone:
        return None
    return db.session.execute(db.select(UserAccount).where(UserAccount.phone == phone)).scalar_one_or_none()


def get_oauth(provider, openid):
    """按 (provider, openid) 查第三方绑定；登录入口，无需 user_id 过滤。（ACC-02）"""
    if not provider or not openid:
        return None
    stmt = db.select(UserOAuth).where(UserOAuth.provider == provider, UserOAuth.openid == openid)
    return db.session.execute(stmt).scalar_one_or_none()


def create_oauth_user_with_profile(provider, openid, unionid, nickname, now):
    """首次第三方登录自动建档：创建 user_account（phone=None）、初始 user_profile 与 user_oauth 绑定。（ACC-02）"""
    user = UserAccount(phone=None, nickname=nickname, status="active", last_login_at=now)
    db.session.add(user)
    db.session.flush()
    profile = UserProfile(
        user_id=user.id,
        personality=[],
        habits=[],
        aesthetic=[],
        weakness=[],
        emotion_tendency=[],
        questionnaire_version="v0",
    )
    db.session.add(profile)
    oauth = UserOAuth(
        user_id=user.id,
        provider=provider,
        openid=openid,
        unionid=unionid or "",
        created_at=now,
        updated_at=now,
    )
    db.session.add(oauth)
    db.session.flush()
    return user, oauth


def create_user_with_profile(phone, nickname, now):
    """首次登录自动建档：创建 user_account 与初始空 user_profile。（ACC-01）"""
    user = UserAccount(phone=phone, nickname=nickname, status="active", last_login_at=now)
    db.session.add(user)
    db.session.flush()
    profile = UserProfile(
        user_id=user.id,
        personality=[],
        habits=[],
        aesthetic=[],
        weakness=[],
        emotion_tendency=[],
        questionnaire_version="v0",
    )
    db.session.add(profile)
    return user


def upsert_device(user_id, device_id, platform, now, *, for_update=False):
    """登录时 upsert 当前设备；必须带 user_id 过滤；并发回退传 for_update=True 走 MySQL 当前读。（ACC-01 / ACC-02 / ACC-07）"""
    stmt = db.select(UserDevice).where(UserDevice.user_id == user_id, UserDevice.device_id == device_id)
    if for_update:
        stmt = stmt.with_for_update()
    device = db.session.execute(stmt).scalar_one_or_none()
    if device is None:
        device = UserDevice(
            user_id=user_id,
            device_id=device_id,
            platform=platform,
            last_active_at=now,
            token_version=1,
        )
        db.session.add(device)
        db.session.flush()
    else:
        if platform:
            device.platform = platform
        device.last_active_at = now
        device.revoked_at = None
        if not device.token_version:
            device.token_version = 1
        db.session.flush()
    return device


ME_UPDATABLE_FIELDS = ("nickname", "avatar_url", "grade", "major", "goal")


def get_user_by_id(user_id, *, for_update=False):
    """查 user_account 主键；必须按 user_id 过滤，禁止查他人。（ACC-03 / ACC-08）"""
    stmt = db.select(UserAccount).where(UserAccount.id == user_id)
    if for_update:
        stmt = stmt.with_for_update()
    return db.session.execute(stmt).scalar_one_or_none()


def update_user(user_id, payload, now=None):
    """更新 user_account 白名单字段；必须带 user_id 条件。（ACC-03）"""
    user = get_user_by_id(user_id)
    if user is None:
        return None
    changed = False
    for field in ME_UPDATABLE_FIELDS:
        if field in payload:
            setattr(user, field, payload[field])
            changed = True
    if changed and now is not None:
        user.updated_at = now
    return user


PRIVACY_FIELDS = ("show_online", "personalized_rec", "push_enabled")


def get_profile_by_user(user_id):
    """查 user_profile.user_id（唯一）；必须按 user_id 过滤。（ACC-06）"""
    return db.session.execute(db.select(UserProfile).where(UserProfile.user_id == user_id)).scalar_one_or_none()


def create_default_profile(user_id):
    """为缺少画像记录的老用户补建默认空画像。（ACC-06）"""
    profile = UserProfile(
        user_id=user_id,
        personality=[],
        habits=[],
        aesthetic=[],
        weakness=[],
        emotion_tendency=[],
        questionnaire_version="v0",
    )
    db.session.add(profile)
    db.session.flush()
    return profile


def update_privacy(user_id, payload, now=None):
    """更新 user_profile 隐私字段；必须带 user_id。（ACC-06）"""
    profile = get_profile_by_user(user_id)
    if profile is None:
        profile = create_default_profile(user_id)
    changed = False
    for field in PRIVACY_FIELDS:
        if field in payload:
            setattr(profile, field, bool(payload[field]))
            changed = True
    if changed and now is not None:
        profile.updated_at = now
    return profile


def save_questionnaire(user_id, tags, version, completed_at, now=None):
    """更新 user_profile 五类画像标签、版本号与完成时间；必须带 user_id。（ACC-04 / ACC-05）"""
    profile = get_profile_by_user(user_id)
    if profile is None:
        profile = create_default_profile(user_id)
    profile.personality = list(tags["personality"])
    profile.habits = list(tags["habits"])
    profile.aesthetic = list(tags["aesthetic"])
    profile.weakness = list(tags["weakness"])
    profile.emotion_tendency = list(tags["emotion_tendency"])
    profile.questionnaire_version = version
    profile.completed_at = completed_at
    if now is not None:
        profile.updated_at = now
    return profile


def list_devices(user_id):
    """查本人未下线的登录设备，按最近活跃时间倒序；必须按 user_id 过滤。（ACC-07）"""
    stmt = (
        db.select(UserDevice)
        .where(UserDevice.user_id == user_id, UserDevice.revoked_at.is_(None))
        .order_by(UserDevice.last_active_at.desc(), UserDevice.id.desc())
    )
    return list(db.session.execute(stmt).scalars().all())


def get_device_by_id(user_id, device_id):
    """按主键查询本人设备记录（用于会话吊销校验）；必须带 user_id 过滤。（ACC-07）"""
    stmt = db.select(UserDevice).where(UserDevice.id == device_id, UserDevice.user_id == user_id)
    return db.session.execute(stmt).scalar_one_or_none()


def revoke_device(user_id, device_id, now) -> bool:
    """原子下线本人指定活跃设备：置 revoked_at 并递增 token_version 防重登复活旧 token。（ACC-07）"""
    stmt = (
        db.update(UserDevice)
        .where(
            UserDevice.id == device_id,
            UserDevice.user_id == user_id,
            UserDevice.revoked_at.is_(None),
        )
        .values(revoked_at=now, token_version=UserDevice.token_version + 1)
    )
    result = db.session.execute(stmt)
    return (result.rowcount or 0) > 0


def list_oauth_bindings(user_id):
    """查本人第三方绑定记录（仅导出非敏感 provider 与绑定时间）；必须带 user_id。（ACC-08）"""
    stmt = (
        db.select(UserOAuth)
        .where(UserOAuth.user_id == user_id)
        .order_by(UserOAuth.id.asc())
    )
    return list(db.session.execute(stmt).scalars().all())


def create_data_subject_request(
    user_id,
    *,
    request_type,
    status,
    reason="",
    scheduled_at=None,
    completed_at=None,
    result_summary=None,
    now=None,
):
    """创建个人数据导出或注销冷静期申请并 flush（不 commit）。（ACC-08）"""
    ts = now or utcnow_naive()
    req = DataSubjectRequest(
        user_id=user_id,
        request_type=request_type,
        status=status,
        reason=reason or "",
        scheduled_at=scheduled_at,
        completed_at=completed_at,
        cancelled_at=None,
        result_summary=dict(result_summary) if isinstance(result_summary, dict) else {},
        created_at=ts,
        updated_at=ts,
    )
    db.session.add(req)
    db.session.flush()
    return req


def get_active_delete_request(user_id, *, for_update=False):
    """查本人当前生效中的冷静期注销申请；必须带 user_id。（ACC-08）"""
    stmt = (
        db.select(DataSubjectRequest)
        .where(
            DataSubjectRequest.user_id == user_id,
            DataSubjectRequest.request_type == "delete",
            DataSubjectRequest.status == "cooling_off",
        )
        .order_by(DataSubjectRequest.id.desc())
        .limit(1)
    )
    if for_update:
        stmt = stmt.with_for_update()
    return db.session.execute(stmt).scalar_one_or_none()


def list_data_subject_requests(user_id, *, request_type=None, page=1, page_size=20):
    """按 created_at DESC, id DESC 分页查询本人数据导出/注销申请，返回 (items, total)。（ACC-08）"""
    filters = [DataSubjectRequest.user_id == user_id]
    if request_type:
        filters.append(DataSubjectRequest.request_type == request_type)

    total = db.session.execute(db.select(func.count(DataSubjectRequest.id)).where(*filters)).scalar() or 0
    offset = (page - 1) * page_size
    items = (
        db.session.execute(
            db.select(DataSubjectRequest)
            .where(*filters)
            .order_by(DataSubjectRequest.created_at.desc(), DataSubjectRequest.id.desc())
            .offset(offset)
            .limit(page_size)
        )
        .scalars()
        .all()
    )
    return items, int(total)
