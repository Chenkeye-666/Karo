"""brain 请求 Schema 声明：严格校验入参，非法一律 422 VALIDATION_ERROR。"""

from marshmallow import EXCLUDE, Schema, ValidationError, fields, pre_load, validate, validates_schema

from app.common.subjects import normalize_subject_tag

MAX_PAGE = 10_000
MAX_INT32 = 2_147_483_647
MAX_INT64 = (1 << 63) - 1


class BaseSchema(Schema):
    class Meta:
        unknown = EXCLUDE


class FileUploadSchema(BaseSchema):
    """POST /brain/files（BRN-01）：multipart 表单中的可选科目标签与原始文件名（file 由 routes 从 request.files 读取）。"""

    subject_tag = fields.String(load_default="", allow_none=True, validate=validate.Length(max=32))
    filename = fields.String(load_default="", allow_none=True, validate=validate.Length(max=255))

    @pre_load
    def normalize(self, data, **kwargs):
        if isinstance(data, dict):
            data = dict(data)
            for key in ("subject_tag", "filename"):
                if data.get(key) is None:
                    data[key] = ""
                elif isinstance(data.get(key), str):
                    data[key] = data[key].strip()
        return data


class FileListSchema(BaseSchema):
    """GET /brain/files（BRN-05）：关键词 / 类型 / 科目筛选 + 分页。"""

    keyword = fields.String(load_default=None, allow_none=True, validate=validate.Length(max=64))
    file_type = fields.String(load_default=None, allow_none=True, validate=validate.OneOf(["pdf", "image", "word", "txt"]))
    subject_tag = fields.String(load_default=None, allow_none=True, validate=validate.Length(max=32))
    page = fields.Integer(load_default=1, validate=validate.Range(min=1, max=MAX_PAGE))
    page_size = fields.Integer(load_default=20, validate=validate.Range(min=1, max=50))

    @pre_load
    def clean_empty_filters(self, data, **kwargs):
        if hasattr(data, "to_dict"):
            data = data.to_dict()
        elif isinstance(data, dict):
            data = dict(data)
        else:
            return data
        for key in ("keyword", "file_type", "subject_tag"):
            val = data.get(key)
            if isinstance(val, str):
                val = val.strip()
                data[key] = val if val else None
        return data


class FileDetailQuerySchema(BaseSchema):
    """GET /brain/files/{id}（BRN-01）：无入参。"""


def _clean_and_validate_tags(raw_tags) -> list[str]:
    tags = raw_tags or []
    if len(tags) > 20:
        raise ValidationError({"tags": ["标签最多 20 个"]})
    cleaned = []
    for item in tags:
        if not isinstance(item, str):
            raise ValidationError({"tags": ["每个标签必须为字符串"]})
        s = item.strip()
        if len(s) > 32:
            raise ValidationError({"tags": ["单个标签长度不能超过 32 字"]})
        if s and s not in cleaned:
            cleaned.append(s)
    return cleaned


class NoteCreateSchema(BaseSchema):
    """POST /brain/notes（BRN-02）：标题 + Markdown 正文（≤2 万字）+ 可选标签数组。"""

    title = fields.String(required=True, validate=validate.Length(min=1, max=128))
    content_md = fields.String(required=True, validate=validate.Length(min=1, max=20000))
    tags = fields.List(fields.Raw(), load_default=list)

    @pre_load
    def strip_fields(self, data, **kwargs):
        if isinstance(data, dict):
            data = dict(data)
            if isinstance(data.get("title"), str):
                data["title"] = data["title"].strip()
            if isinstance(data.get("content_md"), str):
                data["content_md"] = data["content_md"].strip()
            if data.get("tags") is None:
                data["tags"] = []
        return data

    @validates_schema
    def validate_tags(self, data, **kwargs):
        data["tags"] = _clean_and_validate_tags(data.get("tags"))


class NoteListSchema(BaseSchema):
    """GET /brain/notes（BRN-02，V0.2）：关键词 / 标签筛选 + 分页。"""

    keyword = fields.String(load_default=None, allow_none=True, validate=validate.Length(max=64))
    tag = fields.String(load_default=None, allow_none=True, validate=validate.Length(max=32))
    page = fields.Integer(load_default=1, validate=validate.Range(min=1, max=MAX_PAGE))
    page_size = fields.Integer(load_default=20, validate=validate.Range(min=1, max=50))

    @pre_load
    def clean_empty_filters(self, data, **kwargs):
        if hasattr(data, "to_dict"):
            data = data.to_dict()
        elif isinstance(data, dict):
            data = dict(data)
        else:
            return data
        for key in ("keyword", "tag"):
            val = data.get(key)
            if isinstance(val, str):
                val = val.strip()
                data[key] = val if val else None
        return data


class NoteDetailQuerySchema(BaseSchema):
    """GET /brain/notes/{id}（BRN-02）：无入参。"""


class NoteUpdateSchema(BaseSchema):
    """PATCH /brain/notes/{id}（BRN-06，V0.2）：标题/正文/标签至少传一项，支持 version 乐观锁。"""

    title = fields.String(validate=validate.Length(min=1, max=128))
    content_md = fields.String(validate=validate.Length(min=1, max=20000))
    tags = fields.List(fields.Raw())
    version = fields.Integer(strict=True, validate=validate.Range(min=1, max=MAX_INT32))

    @pre_load
    def strip_fields(self, data, **kwargs):
        if isinstance(data, dict):
            data = dict(data)
            if isinstance(data.get("title"), str):
                data["title"] = data["title"].strip()
            if isinstance(data.get("content_md"), str):
                data["content_md"] = data["content_md"].strip()
        return data

    @validates_schema
    def validate_patch(self, data, **kwargs):
        if not any(k in data for k in ("title", "content_md", "tags")):
            raise ValidationError({"_schema": ["至少提供一个待更新字段（title / content_md / tags）"]})
        if "tags" in data:
            data["tags"] = _clean_and_validate_tags(data["tags"])


class DiaryCreateSchema(BaseSchema):
    """POST /brain/diaries（BRN-03）：日期 + 正文（1–2000 字）+ 可选心情（≤16 字）。"""

    entry_date = fields.Date(required=True)
    mood = fields.String(load_default="", allow_none=True, validate=validate.Length(max=16))
    content = fields.String(required=True, validate=validate.Length(min=1, max=2000))

    @pre_load
    def normalize(self, data, **kwargs):
        if isinstance(data, dict):
            data = dict(data)
            if data.get("mood") is None:
                data["mood"] = ""
            elif isinstance(data.get("mood"), str):
                data["mood"] = data["mood"].strip()
            if isinstance(data.get("content"), str):
                data["content"] = data["content"].strip()
        return data


class DiaryListSchema(BaseSchema):
    """GET /brain/diaries（BRN-03）：可选日期范围 + 分页。"""

    start_date = fields.Date(load_default=None, allow_none=True)
    end_date = fields.Date(load_default=None, allow_none=True)
    page = fields.Integer(load_default=1, validate=validate.Range(min=1, max=MAX_PAGE))
    page_size = fields.Integer(load_default=20, validate=validate.Range(min=1, max=50))

    @pre_load
    def clean_empty_dates(self, data, **kwargs):
        if hasattr(data, "to_dict"):
            data = data.to_dict()
        elif isinstance(data, dict):
            data = dict(data)
        else:
            return data
        for key in ("start_date", "end_date"):
            val = data.get(key)
            if isinstance(val, str) and not val.strip():
                data[key] = None
        return data

    @validates_schema
    def check_date_range(self, data, **kwargs):
        start_d = data.get("start_date")
        end_d = data.get("end_date")
        if start_d and end_d and start_d > end_d:
            raise ValidationError({"start_date": ["start_date 不能晚于 end_date"]})


class ChatSchema(BaseSchema):
    """POST /brain/chat（BRN-04，W6）：question 必填（去首尾空白 1–500 字）+ 检索范围。"""

    question = fields.String(required=True, validate=validate.Length(min=1, max=500))
    scope = fields.String(load_default="all", validate=validate.OneOf(["file", "note", "all"]))

    @pre_load
    def normalize(self, data, **kwargs):
        if isinstance(data, dict):
            data = dict(data)
            if isinstance(data.get("question"), str):
                data["question"] = data["question"].strip()
            raw_scope = data.get("scope")
            if raw_scope is None:
                data["scope"] = "all"
            elif isinstance(raw_scope, str):
                cleaned = raw_scope.strip().lower()
                data["scope"] = cleaned or "all"
        return data


class FlashcardCreateSchema(BaseSchema):
    """POST /brain/flashcards（BRN-08，V0.3）：创建 SM-2 复习闪卡。"""

    front = fields.String(required=True, validate=validate.Length(min=1, max=500))
    back = fields.String(required=True, validate=validate.Length(min=1, max=2000))
    source_type = fields.String(load_default="manual", validate=validate.OneOf(["manual", "file", "note"]))
    source_id = fields.Integer(load_default=None, allow_none=True, strict=True, validate=validate.Range(min=1, max=MAX_INT64))
    subject_tag = fields.String(load_default="", allow_none=True, validate=validate.Length(max=32))

    @pre_load
    def normalize(self, data, **kwargs):
        if isinstance(data, dict):
            data = dict(data)
            for key in ("front", "back"):
                if isinstance(data.get(key), str):
                    data[key] = data[key].strip()
            raw_source = data.get("source_type")
            if raw_source is None:
                data["source_type"] = "manual"
            elif isinstance(raw_source, str):
                data["source_type"] = raw_source.strip().lower() or "manual"
            raw_subject = data.get("subject_tag")
            if raw_subject is None or isinstance(raw_subject, str):
                data["subject_tag"] = normalize_subject_tag(raw_subject)
        return data

    @validates_schema
    def validate_source_pair(self, data, **kwargs):
        source_type = data.get("source_type", "manual")
        source_id = data.get("source_id")
        if source_type == "manual" and source_id is not None:
            raise ValidationError({"source_id": ["手动创建闪卡（source_type=manual）不可指定 source_id"]})
        if source_type in ("file", "note") and source_id is None:
            raise ValidationError({"source_id": ["关联文件或笔记创建闪卡必须提供 source_id"]})


class FlashcardListSchema(BaseSchema):
    """GET /brain/flashcards（BRN-08，V0.3 骨架）：闪卡分页与待复习筛选。"""

    due_only = fields.Boolean(load_default=False)
    subject_tag = fields.String(load_default=None, allow_none=True, validate=validate.Length(max=32))
    page = fields.Integer(load_default=1, validate=validate.Range(min=1, max=MAX_PAGE))
    page_size = fields.Integer(load_default=20, validate=validate.Range(min=1, max=50))

    @pre_load
    def clean_filters(self, data, **kwargs):
        if hasattr(data, "to_dict"):
            data = data.to_dict()
        elif isinstance(data, dict):
            data = dict(data)
        else:
            return data
        raw_due = data.get("due_only")
        if raw_due is None:
            data["due_only"] = False
        elif isinstance(raw_due, str):
            stripped_due = raw_due.strip()
            data["due_only"] = stripped_due if stripped_due else False
        raw_subject = data.get("subject_tag")
        if isinstance(raw_subject, str):
            val = raw_subject.strip()
            data["subject_tag"] = val or None
        return data


class FlashcardReviewSchema(BaseSchema):
    """POST /brain/flashcards/{id}/review（BRN-08，V0.3 / V1.0 条件写加固）：
    SM-2 复习评分（0..5 严格整数）；可选传 expected_repetitions / expected_last_review_at 防双机并发重复评分。
    """

    quality = fields.Integer(required=True, strict=True, validate=validate.Range(min=0, max=5))
    expected_repetitions = fields.Integer(strict=True, validate=validate.Range(min=0, max=MAX_INT32))
    expected_last_review_at = fields.DateTime(allow_none=True)
