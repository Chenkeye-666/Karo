"""solve 数据访问层：每个查询都必须带 user_id 过滤；禁止跨模块查表；事务在 service 层提交。"""

from sqlalchemy import func

from app.extensions import db
from app.modules.solve.models import STATUS_SOLVED, SolveOcrRecord, SolveSession, WrongQuestion


def create_solve_session(user_id, fields):
    """插入 solve_session；带 user_id，add + flush（commit 在 service）。（SLV-03）"""
    s = SolveSession(user_id=user_id, **fields)
    db.session.add(s)
    db.session.flush()
    return s


def get_solve_session(user_id, session_id):
    """查 solve_session 主键 + user_id。（SLV-03）"""
    stmt = db.select(SolveSession).where(SolveSession.id == session_id, SolveSession.user_id == user_id)
    return db.session.execute(stmt).scalar_one_or_none()


def list_solve_sessions(user_id, params):
    """查 solve_session（user_id + status=solved + 可选科目筛选），created_at DESC, id DESC 分页；返回 (rows, total)。（SLV-06）"""
    conditions = [SolveSession.user_id == user_id, SolveSession.status == STATUS_SOLVED]
    subject_tag = params.get("subject_tag")
    if subject_tag:
        conditions.append(SolveSession.subject_tag == subject_tag)
    total = db.session.execute(
        db.select(func.count()).select_from(SolveSession).where(*conditions)
    ).scalar_one()
    rows = db.session.execute(
        db.select(SolveSession).where(*conditions)
        .order_by(SolveSession.created_at.desc(), SolveSession.id.desc())
        .offset((params["page"] - 1) * params["page_size"])
        .limit(params["page_size"])
    ).scalars().all()
    return rows, total


def create_wrong_question(user_id, fields):
    """插入 wrong_question；add + flush（commit 在 service）。（SLV-04）"""
    w = WrongQuestion(user_id=user_id, **fields)
    db.session.add(w)
    db.session.flush()
    return w


def get_wrong_question(user_id, wrong_id):
    """查 wrong_question 主键 + user_id。（SLV-05）"""
    stmt = db.select(WrongQuestion).where(WrongQuestion.id == wrong_id, WrongQuestion.user_id == user_id)
    return db.session.execute(stmt).scalar_one_or_none()


def get_wrong_by_hash(user_id, question_hash):
    """查 user_id + question_hash 是否已有错题。（SLV-04）"""
    stmt = db.select(WrongQuestion).where(WrongQuestion.user_id == user_id, WrongQuestion.question_hash == question_hash)
    return db.session.execute(stmt).scalar_one_or_none()


def list_wrong_questions(user_id, params):
    """查 wrong_question（user_id + 可选筛选 + 分页），created_at DESC, id DESC；返回 (rows, total)。（SLV-05）"""
    conditions = [WrongQuestion.user_id == user_id]
    subject_tag = params.get("subject_tag")
    review_status = params.get("review_status")
    if subject_tag:
        conditions.append(WrongQuestion.subject_tag == subject_tag)
    if review_status:
        conditions.append(WrongQuestion.review_status == review_status)
    total = db.session.execute(
        db.select(func.count()).select_from(WrongQuestion).where(*conditions)
    ).scalar_one()
    rows = db.session.execute(
        db.select(WrongQuestion).where(*conditions)
        .order_by(WrongQuestion.created_at.desc(), WrongQuestion.id.desc())
        .offset((params["page"] - 1) * params["page_size"])
        .limit(params["page_size"])
    ).scalars().all()
    return rows, total


def update_wrong_question(user_id, wrong_id, fields):
    """更新 wrong_question（setattr + flush）；未命中返回 None。（SLV-05）"""
    rec = get_wrong_question(user_id, wrong_id)
    if rec is None:
        return None
    for key, value in fields.items():
        setattr(rec, key, value)
    db.session.flush()
    return rec


def delete_wrong_question(user_id, wrong_id):
    """删除 wrong_question；未命中返回 False。（SLV-05）"""
    rec = get_wrong_question(user_id, wrong_id)
    if rec is None:
        return False
    db.session.delete(rec)
    return True


def get_ocr_record(user_id, image_hash):
    """按 (user_id, image_hash) 查拍照识题缓存记录（SLV-01）。"""
    stmt = db.select(SolveOcrRecord).where(
        SolveOcrRecord.user_id == user_id, SolveOcrRecord.image_hash == image_hash
    )
    return db.session.execute(stmt).scalar_one_or_none()


def create_ocr_record(user_id, fields):
    """插入 solve_ocr_record；add + flush（commit 在 service）。（SLV-01）"""
    rec = SolveOcrRecord(user_id=user_id, **fields)
    db.session.add(rec)
    db.session.flush()
    return rec


def list_ocr_records(user_id, params):
    """查 user_id 全部 OCR 缓存记录，created_at DESC, id DESC 分页；返回 (items, total)。（ACC-08 导出只读）"""
    conditions = [SolveOcrRecord.user_id == user_id]
    total = db.session.execute(
        db.select(func.count()).select_from(SolveOcrRecord).where(*conditions)
    ).scalar_one()
    items = db.session.execute(
        db.select(SolveOcrRecord).where(*conditions)
        .order_by(SolveOcrRecord.created_at.desc(), SolveOcrRecord.id.desc())
        .offset((params["page"] - 1) * params["page_size"])
        .limit(params["page_size"])
    ).scalars().all()
    return items, total
