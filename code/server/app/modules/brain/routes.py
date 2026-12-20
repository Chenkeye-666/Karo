"""brain 路由层：已实现 W4/W6 8 个端点（files/notes/diaries/chat），其余 4 个 V0.2 W7 端点保持 501 占位。"""

from flask import Blueprint, g, request

from app.common.auth import auth_required
from app.common.errors import get_json_object
from app.common.response import failure, success
from app.common.streaming import stream_ndjson
from app.modules.brain import service
from app.modules.brain.schemas import (
    ChatSchema,
    DiaryCreateSchema,
    DiaryListSchema,
    FileListSchema,
    FileUploadSchema,
    NoteCreateSchema,
)

bp = Blueprint("brain", __name__, url_prefix="/api/v1/brain")


def _todo(path, func, owner, sprint, spec):
    message = f"brain {path}：负责人 {owner} / Sprint {sprint} / 功能 {func} / 规格书 {spec}"
    return failure("NOT_IMPLEMENTED", message, 501)


@bp.post("/files")
@auth_required
def upload_file():
    payload = FileUploadSchema().load(request.form.to_dict())
    file_storage = request.files.get("file")
    return success(service.upload_file(g.user_id, file_storage, payload), status=201)


@bp.get("/files")
@auth_required
def list_files():
    params = FileListSchema().load(request.args)
    return success(service.list_files(g.user_id, params))


@bp.get("/files/<int:file_id>")
@auth_required
def get_file(file_id):
    return success(service.get_file(g.user_id, file_id))


@bp.delete("/files/<int:file_id>")
@auth_required
def delete_file(file_id):
    return _todo("DELETE /files/{id}", "BRN-06", "B", "后续", "§4 BRN-06")


@bp.post("/notes")
@auth_required
def create_note():
    payload = NoteCreateSchema().load(get_json_object())
    return success(service.create_note(g.user_id, payload), status=201)


@bp.get("/notes")
@auth_required
def list_notes():
    return _todo("GET /notes", "BRN-02", "B", "后续", "§4 BRN-02")


@bp.get("/notes/<int:note_id>")
@auth_required
def get_note(note_id):
    return success(service.get_note(g.user_id, note_id))


@bp.patch("/notes/<int:note_id>")
@auth_required
def update_note(note_id):
    return _todo("PATCH /notes/{id}", "BRN-06", "B", "后续", "§4 BRN-06")


@bp.delete("/notes/<int:note_id>")
@auth_required
def delete_note(note_id):
    return _todo("DELETE /notes/{id}", "BRN-06", "B", "后续", "§4 BRN-06")


@bp.post("/diaries")
@auth_required
def create_diary():
    payload = DiaryCreateSchema().load(get_json_object())
    return success(service.create_diary(g.user_id, payload), status=201)


@bp.get("/diaries")
@auth_required
def list_diaries():
    params = DiaryListSchema().load(request.args)
    return success(service.list_diaries(g.user_id, params))


@bp.post("/chat")
@auth_required
def chat():
    payload = ChatSchema().load(get_json_object())
    return stream_ndjson(service.stream_chat_events(g.user_id, payload, g.client_tz))
