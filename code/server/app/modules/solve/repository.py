"""solve 数据访问层：每个查询都必须带 user_id 过滤；禁止跨模块查表；事务在 service 层提交。"""

from app.extensions import db
from app.modules.solve.models import SolveSession, WrongQuestion


def create_ocr_task(user_id, payload):
    """记录 OCR 任务（image_url/user_id）；必须带 user_id。（SLV-01）"""
    raise NotImplementedError("solve.create_ocr_task 待实现（SLV-01）")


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
    """查 solve_session（user_id + 分页）；必须带 user_id。（SLV-06）"""
    raise NotImplementedError("solve.list_solve_sessions 待实现（SLV-06）")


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
    """查 wrong_question（user_id + 可选筛选），created_at DESC, id DESC。（SLV-05）"""
    stmt = db.select(WrongQuestion).where(WrongQuestion.user_id == user_id)
    subject_tag = params.get("subject_tag")
    review_status = params.get("review_status")
    if subject_tag:
        stmt = stmt.where(WrongQuestion.subject_tag == subject_tag)
    if review_status:
        stmt = stmt.where(WrongQuestion.review_status == review_status)
    stmt = stmt.order_by(WrongQuestion.created_at.desc(), WrongQuestion.id.desc())
    return db.session.execute(stmt).scalars().all()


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


def get_solve_hint(user_id, payload):
    """查 solve_session + 提示状态（user_id）。（SLV-07）"""
    raise NotImplementedError("solve.get_solve_hint 待实现（SLV-07）")


def list_variant_questions(user_id, payload):
    """按知识点查变式题池（user_id 归属校验）。（SLV-08）"""
    raise NotImplementedError("solve.list_variant_questions 待实现（SLV-08）")
