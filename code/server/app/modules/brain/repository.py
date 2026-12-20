"""brain 数据访问层：所有查询必须带 user_id 过滤，禁止跨模块查表，不在本层 commit。"""

from sqlalchemy import and_, func, or_

from app.common.subjects import DEFAULT_SUBJECT_TAG
from app.extensions import db
from app.modules.brain.models import BrainChunk, BrainDiary, BrainFile, BrainNote, utcnow_naive


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def get_file_by_hash(user_id, file_hash):
    """按 user_id + hash 查文件（上传去重 / 失败重试）。（BRN-01）"""
    return db.session.execute(
        db.select(BrainFile).where(BrainFile.user_id == user_id, BrainFile.hash == file_hash)
    ).scalar_one_or_none()


def get_file_by_id(user_id, file_id):
    """按 user_id + id 查文件详情。（BRN-01）"""
    return db.session.execute(
        db.select(BrainFile).where(BrainFile.user_id == user_id, BrainFile.id == file_id)
    ).scalar_one_or_none()


def create_brain_file(user_id, *, title, file_type, oss_url, file_hash, subject_tag=DEFAULT_SUBJECT_TAG, now=None):
    """创建 brain_file（初始 parse_status='parsing'）并 flush（不 commit）。（BRN-01）"""
    ts = now or utcnow_naive()
    rec = BrainFile(
        user_id=user_id,
        title=title,
        file_type=file_type,
        oss_url=oss_url,
        hash=file_hash,
        subject_tag=subject_tag or DEFAULT_SUBJECT_TAG,
        parse_status="parsing",
        summary="",
        created_at=ts,
    )
    db.session.add(rec)
    db.session.flush()
    return rec


def claim_file_for_retry(user_id, file_id, *, title, file_type, oss_url, subject_tag, stale_before, now=None):
    """原子抢占 failed 或超时卡死 parsing 文件以重试解析（更新 file_type/title/oss_url，不 commit）。"""
    ts = now or utcnow_naive()
    values = {
        "title": title,
        "file_type": file_type,
        "oss_url": oss_url,
        "parse_status": "parsing",
        "summary": "",
        "created_at": ts,
    }
    if subject_tag:
        values["subject_tag"] = subject_tag

    retryable = or_(
        BrainFile.parse_status == "failed",
        and_(BrainFile.parse_status == "parsing", BrainFile.created_at <= stale_before),
    )
    res = db.session.execute(
        db.update(BrainFile)
        .where(BrainFile.user_id == user_id, BrainFile.id == file_id, retryable)
        .values(**values)
    )
    return res.rowcount == 1


def list_brain_files(user_id, *, keyword=None, file_type=None, subject_tag=None, page=1, page_size=20):
    """按 user_id + 关键词/类型/科目筛选并分页返回 (items, total)。（BRN-05）"""
    filters = [BrainFile.user_id == user_id]
    if file_type:
        filters.append(BrainFile.file_type == file_type)
    if subject_tag:
        filters.append(BrainFile.subject_tag == subject_tag)
    if keyword:
        pattern = f"%{_escape_like(keyword)}%"
        filters.append(or_(BrainFile.title.like(pattern, escape="\\"), BrainFile.summary.like(pattern, escape="\\")))

    total = db.session.execute(db.select(func.count(BrainFile.id)).where(*filters)).scalar() or 0
    offset = (page - 1) * page_size
    items = (
        db.session.execute(
            db.select(BrainFile).where(*filters).order_by(BrainFile.id.desc()).offset(offset).limit(page_size)
        )
        .scalars()
        .all()
    )
    return items, int(total)


def replace_chunks(user_id, source_type, source_id, chunk_texts, now=None):
    """替换某份资源的全部切片（带 user_id 过滤，不 commit）。"""
    ts = now or utcnow_naive()
    db.session.execute(
        db.delete(BrainChunk).where(
            BrainChunk.user_id == user_id,
            BrainChunk.source_type == source_type,
            BrainChunk.source_id == source_id,
        )
    )
    chunks = []
    for seq, text in enumerate(chunk_texts):
        chunk = BrainChunk(
            user_id=user_id,
            source_type=source_type,
            source_id=source_id,
            seq=seq,
            content=text,
            created_at=ts,
        )
        db.session.add(chunk)
        chunks.append(chunk)
    db.session.flush()
    return chunks


def list_chunks(user_id, source_type, source_id):
    """按 seq 升序查某份资源的切片（带 user_id 过滤）。"""
    return (
        db.session.execute(
            db.select(BrainChunk)
            .where(
                BrainChunk.user_id == user_id,
                BrainChunk.source_type == source_type,
                BrainChunk.source_id == source_id,
            )
            .order_by(BrainChunk.seq.asc(), BrainChunk.id.asc())
        )
        .scalars()
        .all()
    )


def create_brain_note(user_id, *, title, content_md, tags=None, now=None):
    """创建 Markdown 笔记并 flush（不 commit）。（BRN-02）"""
    ts = now or utcnow_naive()
    note = BrainNote(
        user_id=user_id,
        title=title,
        content_md=content_md,
        tags=list(tags or []),
        version=1,
        created_at=ts,
        updated_at=ts,
    )
    db.session.add(note)
    db.session.flush()
    return note


def get_note_by_id(user_id, note_id):
    """按 user_id + id 查笔记详情。（BRN-02）"""
    return db.session.execute(
        db.select(BrainNote).where(BrainNote.user_id == user_id, BrainNote.id == note_id)
    ).scalar_one_or_none()


def create_brain_diary(user_id, *, entry_date, mood="", content="", now=None):
    """创建学习日记并 flush（同日允许写入多篇，不 commit）。（BRN-03）"""
    ts = now or utcnow_naive()
    diary = BrainDiary(
        user_id=user_id,
        entry_date=entry_date,
        mood=mood or "",
        content=content,
        created_at=ts,
    )
    db.session.add(diary)
    db.session.flush()
    return diary


def list_brain_diaries(user_id, *, start_date=None, end_date=None, page=1, page_size=20):
    """按日期范围查询学习日记时间线（entry_date DESC, id DESC），返回 (items, total)。（BRN-03）"""
    filters = [BrainDiary.user_id == user_id]
    if start_date is not None:
        filters.append(BrainDiary.entry_date >= start_date)
    if end_date is not None:
        filters.append(BrainDiary.entry_date <= end_date)

    total = db.session.execute(db.select(func.count(BrainDiary.id)).where(*filters)).scalar() or 0
    offset = (page - 1) * page_size
    items = (
        db.session.execute(
            db.select(BrainDiary)
            .where(*filters)
            .order_by(BrainDiary.entry_date.desc(), BrainDiary.id.desc())
            .offset(offset)
            .limit(page_size)
        )
        .scalars()
        .all()
    )
    return items, int(total)


def update_brain_note(user_id, note_id, payload):
    """更新 brain_note（乐观锁 version）；必须带 user_id。（BRN-06，后续版本）"""
    raise NotImplementedError("brain.update_brain_note 待实现（BRN-06）")


def list_rag_candidate_chunks(user_id, scope="all", limit=2000):
    """按 user_id + scope 查询有效本人资料切片（严禁跨用户；文件仅取 parse_status='ok'）。（BRN-04）"""
    file_titles: dict[int, str] = {}
    note_titles: dict[int, str] = {}

    if scope in ("all", "file"):
        file_rows = db.session.execute(
            db.select(BrainFile.id, BrainFile.title).where(
                BrainFile.user_id == user_id,
                BrainFile.parse_status == "ok",
            )
        ).all()
        file_titles = {int(row[0]): row[1] for row in file_rows}

    if scope in ("all", "note"):
        note_rows = db.session.execute(
            db.select(BrainNote.id, BrainNote.title).where(BrainNote.user_id == user_id)
        ).all()
        note_titles = {int(row[0]): row[1] for row in note_rows}

    allowed_types = []
    if file_titles:
        allowed_types.append("file")
    if note_titles:
        allowed_types.append("note")
    if not allowed_types:
        return []

    stmt = (
        db.select(BrainChunk.source_type, BrainChunk.source_id, BrainChunk.seq, BrainChunk.content)
        .where(
            BrainChunk.user_id == user_id,
            BrainChunk.source_type.in_(allowed_types),
        )
        .order_by(BrainChunk.id.desc())
        .limit(limit)
    )
    rows = db.session.execute(stmt).all()

    candidates = []
    for source_type, source_id, seq, content in rows:
        sid = int(source_id)
        if source_type == "file":
            title = file_titles.get(sid)
        elif source_type == "note":
            title = note_titles.get(sid)
        else:
            title = None
        if title is None or not (content or "").strip():
            continue
        candidates.append(
            {
                "source_type": source_type,
                "source_id": sid,
                "title": title,
                "seq": int(seq),
                "content": content,
            }
        )
    return candidates


def search_brain_chunks(user_id, query, scope="all"):
    """兼容旧签名入口：按 user_id + scope 检索本人资料切片。（BRN-04）"""
    del query
    return list_rag_candidate_chunks(user_id, scope=scope)
