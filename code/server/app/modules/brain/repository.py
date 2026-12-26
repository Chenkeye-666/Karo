"""brain 数据访问层：所有查询必须带 user_id 过滤（且排除已软删记录），禁止跨模块查表，不在本层 commit。"""

import json

from sqlalchemy import and_, func, or_

from app.common.subjects import DEFAULT_SUBJECT_TAG
from app.extensions import db
from app.modules.brain.models import BrainChunk, BrainDiary, BrainFile, BrainFlashcard, BrainNote, utcnow_naive


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def get_file_by_hash(user_id, file_hash):
    """按 user_id + hash 查未软删文件（上传去重 / 失败重试）。（BRN-01）"""
    return db.session.execute(
        db.select(BrainFile).where(
            BrainFile.user_id == user_id,
            BrainFile.hash == file_hash,
            BrainFile.deleted_at.is_(None),
        )
    ).scalar_one_or_none()


def get_file_by_id(user_id, file_id, *, for_update=False):
    """按 user_id + id 查未软删文件详情。（BRN-01 / BRN-06）"""
    stmt = db.select(BrainFile).where(
        BrainFile.user_id == user_id,
        BrainFile.id == file_id,
        BrainFile.deleted_at.is_(None),
    )
    if for_update:
        stmt = stmt.with_for_update()
    return db.session.execute(stmt).scalar_one_or_none()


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
        .where(
            BrainFile.user_id == user_id,
            BrainFile.id == file_id,
            BrainFile.deleted_at.is_(None),
            retryable,
        )
        .values(**values)
    )
    return res.rowcount == 1


def list_brain_files(user_id, *, keyword=None, file_type=None, subject_tag=None, page=1, page_size=20):
    """按 user_id + 关键词/类型/科目筛选并分页返回未软删文件 (items, total)。（BRN-05）"""
    filters = [BrainFile.user_id == user_id, BrainFile.deleted_at.is_(None)]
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


def delete_chunks(user_id, source_type, source_id):
    """物理删除某份资源的全部切片（带 user_id 过滤，不 commit）。（BRN-06）"""
    res = db.session.execute(
        db.delete(BrainChunk).where(
            BrainChunk.user_id == user_id,
            BrainChunk.source_type == source_type,
            BrainChunk.source_id == source_id,
        )
    )
    return res.rowcount


def replace_chunks(user_id, source_type, source_id, chunk_texts, now=None):
    """替换某份资源的全部切片（带 user_id 过滤，不 commit）。"""
    ts = now or utcnow_naive()
    delete_chunks(user_id, source_type, source_id)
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
    """按 user_id + id 查未软删笔记详情。（BRN-02）"""
    return db.session.execute(
        db.select(BrainNote).where(
            BrainNote.user_id == user_id,
            BrainNote.id == note_id,
            BrainNote.deleted_at.is_(None),
        )
    ).scalar_one_or_none()


def list_brain_notes(user_id, *, keyword=None, tag=None, page=1, page_size=20):
    """按 user_id + 关键词/标签分页查询未软删笔记（updated_at DESC, id DESC），返回 (items, total)。（BRN-02）"""
    filters = [BrainNote.user_id == user_id, BrainNote.deleted_at.is_(None)]
    if keyword:
        pattern = f"%{_escape_like(keyword)}%"
        filters.append(or_(BrainNote.title.like(pattern, escape="\\"), BrainNote.content_md.like(pattern, escape="\\")))

    offset = (page - 1) * page_size
    if tag is not None:
        dialect_name = db.session.get_bind().dialect.name
        if dialect_name == "mysql":
            filters.append(BrainNote.tags.is_not(None))
            filters.append(func.json_type(BrainNote.tags) == "ARRAY")
            filters.append(func.json_contains(BrainNote.tags, json.dumps(tag, ensure_ascii=False)) == 1)
        else:
            rows = db.session.execute(
                db.select(BrainNote.id, BrainNote.tags)
                .where(*filters)
                .order_by(BrainNote.updated_at.desc(), BrainNote.id.desc())
            ).all()
            matched_ids = [
                int(row_id)
                for row_id, row_tags in rows
                if isinstance(row_tags, list) and tag in row_tags
            ]
            total = len(matched_ids)
            page_ids = matched_ids[offset : offset + page_size]
            if not page_ids:
                return [], total
            fetched = (
                db.session.execute(
                    db.select(BrainNote).where(
                        BrainNote.user_id == user_id,
                        BrainNote.deleted_at.is_(None),
                        BrainNote.id.in_(page_ids),
                    )
                )
                .scalars()
                .all()
            )
            by_id = {int(item.id): item for item in fetched}
            return [by_id[nid] for nid in page_ids if nid in by_id], total

    total = db.session.execute(db.select(func.count(BrainNote.id)).where(*filters)).scalar() or 0
    items = (
        db.session.execute(
            db.select(BrainNote)
            .where(*filters)
            .order_by(BrainNote.updated_at.desc(), BrainNote.id.desc())
            .offset(offset)
            .limit(page_size)
        )
        .scalars()
        .all()
    )
    return items, int(total)


def soft_delete_brain_file(user_id, file_id, *, deleted_hash, now=None):
    """原子软删本人未删文件并改写 hash/清空 oss_url 防重传 409（不 commit）。（BRN-06）"""
    ts = now or utcnow_naive()
    res = db.session.execute(
        db.update(BrainFile)
        .where(
            BrainFile.user_id == user_id,
            BrainFile.id == file_id,
            BrainFile.deleted_at.is_(None),
        )
        .values(deleted_at=ts, hash=deleted_hash, oss_url="")
    )
    return res.rowcount == 1


def soft_delete_brain_note(user_id, note_id, *, now=None):
    """原子软删本人未删笔记（不 commit）。（BRN-06）"""
    ts = now or utcnow_naive()
    res = db.session.execute(
        db.update(BrainNote)
        .where(
            BrainNote.user_id == user_id,
            BrainNote.id == note_id,
            BrainNote.deleted_at.is_(None),
        )
        .values(deleted_at=ts)
    )
    return res.rowcount == 1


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


def update_brain_note(user_id, note_id, payload, *, expected_version=None, now=None):
    """原子更新 brain_note 并递增 version（支持乐观锁 expected_version；必须带 user_id，不 commit）。（BRN-06）"""
    ts = now or utcnow_naive()
    values = {
        "version": BrainNote.version + 1,
        "updated_at": ts,
    }
    if "title" in payload:
        values["title"] = payload["title"]
    if "content_md" in payload:
        values["content_md"] = payload["content_md"]
    if "tags" in payload:
        values["tags"] = list(payload["tags"])

    conds = [
        BrainNote.user_id == user_id,
        BrainNote.id == note_id,
        BrainNote.deleted_at.is_(None),
    ]
    if expected_version is not None:
        conds.append(BrainNote.version == int(expected_version))

    res = db.session.execute(db.update(BrainNote).where(*conds).values(**values))
    return res.rowcount == 1


def list_rag_candidate_chunks(user_id, scope="all", limit=2000):
    """按 user_id + scope 查询有效本人资料切片（严禁跨用户；排除已软删；文件仅取 parse_status='ok'）。（BRN-04）"""
    file_titles: dict[int, str] = {}
    note_titles: dict[int, str] = {}

    if scope in ("all", "file"):
        file_rows = db.session.execute(
            db.select(BrainFile.id, BrainFile.title).where(
                BrainFile.user_id == user_id,
                BrainFile.parse_status == "ok",
                BrainFile.deleted_at.is_(None),
            )
        ).all()
        file_titles = {int(row[0]): row[1] for row in file_rows}

    if scope in ("all", "note"):
        note_rows = db.session.execute(
            db.select(BrainNote.id, BrainNote.title).where(
                BrainNote.user_id == user_id,
                BrainNote.deleted_at.is_(None),
            )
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


def create_brain_flashcard(
    user_id,
    *,
    front,
    back,
    source_type="manual",
    source_id=None,
    subject_tag=DEFAULT_SUBJECT_TAG,
    now=None,
):
    """创建 SM-2 复习闪卡并 flush（不 commit）。（BRN-08）"""
    ts = now or utcnow_naive()
    # due_at 向下截断微秒，避免 MySQL DATETIME(3) 四舍五入进位导致新建闪卡在同毫秒内漏出 due_only 队列
    due_ts = ts.replace(microsecond=0)
    card = BrainFlashcard(
        user_id=user_id,
        source_type=source_type,
        source_id=source_id,
        subject_tag=subject_tag or DEFAULT_SUBJECT_TAG,
        front=front,
        back=back,
        ease_factor=250,
        interval_days=0,
        repetitions=0,
        due_at=due_ts,
        last_review_at=None,
        created_at=ts,
        updated_at=ts,
    )
    db.session.add(card)
    db.session.flush()
    return card


def get_flashcard_by_id(user_id, card_id, *, for_update=False):
    """按 user_id + id 查未软删闪卡。（BRN-08）"""
    stmt = db.select(BrainFlashcard).where(
        BrainFlashcard.user_id == user_id,
        BrainFlashcard.id == card_id,
        BrainFlashcard.deleted_at.is_(None),
    )
    if for_update:
        stmt = stmt.with_for_update()
    return db.session.execute(stmt).scalar_one_or_none()


def list_brain_flashcards(user_id, *, due_only=False, subject_tag=None, now=None, page=1, page_size=20):
    """分页查询本人未软删闪卡，返回 (items, total, due_count)。（BRN-08）"""
    ts = now or utcnow_naive()
    base_filters = [BrainFlashcard.user_id == user_id, BrainFlashcard.deleted_at.is_(None)]
    if subject_tag:
        base_filters.append(BrainFlashcard.subject_tag == subject_tag)

    due_filters = [*base_filters, BrainFlashcard.due_at <= ts]
    due_count = db.session.execute(db.select(func.count(BrainFlashcard.id)).where(*due_filters)).scalar() or 0

    filters = due_filters if due_only else base_filters
    total = due_count if due_only else (
        db.session.execute(db.select(func.count(BrainFlashcard.id)).where(*filters)).scalar() or 0
    )

    offset = (page - 1) * page_size
    order_clause = (
        (BrainFlashcard.due_at.asc(), BrainFlashcard.id.asc())
        if due_only
        else (BrainFlashcard.due_at.asc(), BrainFlashcard.id.desc())
    )
    items = (
        db.session.execute(
            db.select(BrainFlashcard)
            .where(*filters)
            .order_by(*order_clause)
            .offset(offset)
            .limit(page_size)
        )
        .scalars()
        .all()
    )
    return items, int(total), int(due_count)


def soft_delete_brain_flashcard(user_id, card_id, *, now=None):
    """原子软删本人未删闪卡（带 user_id 过滤，不 commit）。（BRN-08）"""
    ts = now or utcnow_naive()
    res = db.session.execute(
        db.update(BrainFlashcard)
        .where(
            BrainFlashcard.user_id == user_id,
            BrainFlashcard.id == card_id,
            BrainFlashcard.deleted_at.is_(None),
        )
        .values(deleted_at=ts, updated_at=ts)
    )
    return res.rowcount == 1
