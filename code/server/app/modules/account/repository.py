"""account 数据访问层：每个查询必须带 user_id 过滤（登录查手机号例外）；禁止跨模块查表；事务在 service 层提交。"""

from app.extensions import db
from app.modules.account.models import UserAccount, UserDevice, UserProfile

# V0.1 暂不落库：进程内内存保存验证码（后续替换为短信通道 + Redis）
_OTP_STORE = {}


def clear_otp_store():
    _OTP_STORE.clear()


def get_otp_record(phone):
    return _OTP_STORE.get(phone)


def save_otp_code(phone, code, sent_at, expires_at):
    """保存 6 位验证码及时间戳（暂不落库）。（ACC-01）"""
    _OTP_STORE[phone] = {"code": code, "sent_at": sent_at, "expires_at": expires_at, "attempts": 0}


def increment_otp_attempts(phone):
    record = _OTP_STORE.get(phone)
    if record is None:
        return 0
    record["attempts"] += 1
    return record["attempts"]


def delete_otp_code(phone):
    _OTP_STORE.pop(phone, None)


def get_user_by_phone(phone):
    """查 user_account.phone（唯一索引）；登录入口，无需 user_id 过滤。（ACC-01）"""
    return db.session.execute(db.select(UserAccount).where(UserAccount.phone == phone)).scalar_one_or_none()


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


def upsert_device(user_id, device_id, platform, now):
    """登录时 upsert 当前设备；必须带 user_id 过滤。（ACC-01 / ACC-07）"""
    stmt = db.select(UserDevice).where(UserDevice.user_id == user_id, UserDevice.device_id == device_id)
    device = db.session.execute(stmt).scalar_one_or_none()
    if device is None:
        device = UserDevice(user_id=user_id, device_id=device_id, platform=platform, last_active_at=now)
        db.session.add(device)
    else:
        if platform:
            device.platform = platform
        device.last_active_at = now
        device.revoked_at = None
    return device

ME_UPDATABLE_FIELDS = ("nickname", "avatar_url", "grade", "major", "goal")


def get_user_by_id(user_id):
    """查 user_account 主键；必须按 user_id 过滤，禁止查他人。（ACC-03）"""
    return db.session.execute(db.select(UserAccount).where(UserAccount.id == user_id)).scalar_one_or_none()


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
