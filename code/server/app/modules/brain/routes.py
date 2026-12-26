"""brain 路由层：全部 16 个端点已落地（files / notes / diaries / chat / flashcards）。"""

from flask import Blueprint, g, request

from app.common.auth import auth_required
from app.common.errors import get_json_object
from app.common.response import success
from app.common.streaming import stream_ndjson
from app.modules.brain import service
from app.modules.brain.schemas import (
    ChatSchema,
    DiaryCreateSchema,
    DiaryListSchema,
    FileListSchema,
    FileUploadSchema,
    FlashcardCreateSchema,
    FlashcardListSchema,
    FlashcardReviewSchema,
    NoteCreateSchema,
    NoteListSchema,
    NoteUpdateSchema,
)

bp = Blueprint("brain", __name__, url_prefix="/api/v1/brain")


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
    return success(service.delete_file(g.user_id, file_id))


@bp.post("/notes")
@auth_required
def create_note():
    payload = NoteCreateSchema().load(get_json_object())
    return success(service.create_note(g.user_id, payload), status=201)


@bp.get("/notes")
@auth_required
def list_notes():
    params = NoteListSchema().load(request.args)
    return success(service.list_notes(g.user_id, params))


@bp.get("/notes/<int:note_id>")
@auth_required
def get_note(note_id):
    return success(service.get_note(g.user_id, note_id))


@bp.patch("/notes/<int:note_id>")
@auth_required
def update_note(note_id):
    payload = NoteUpdateSchema().load(get_json_object())
    return success(service.update_note(g.user_id, note_id, payload))


@bp.delete("/notes/<int:note_id>")
@auth_required
def delete_note(note_id):
    return success(service.delete_note(g.user_id, note_id))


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


@bp.post("/flashcards")
@auth_required
def create_flashcard():
    payload = FlashcardCreateSchema().load(get_json_object())
    return success(service.create_flashcard(g.user_id, payload), status=201)


@bp.get("/flashcards")
@auth_required
def list_flashcards():
    params = FlashcardListSchema().load(request.args)
    return success(service.list_flashcards(g.user_id, params))


@bp.post("/flashcards/<int:card_id>/review")
@auth_required
def review_flashcard(card_id):
    payload = FlashcardReviewSchema().load(get_json_object())
    return success(service.review_flashcard(g.user_id, card_id, payload))


@bp.delete("/flashcards/<int:card_id>")
@auth_required
def delete_flashcard(card_id):
    return success(service.delete_flashcard(g.user_id, card_id))
