"""brain 模块全量测试：BRN-01/02/03/05、上传解析/去重/413、异步解析、笔记/日记、跨用户隔离与 palace 只读归属校验。"""

import io
import time
import zipfile

import pytest

from app import create_app
from app.config import TestingConfig
from app.extensions import db
from app.modules.account import repository as acc_repo
from app.modules.brain import service as brain_service
from app.modules.brain.models import BrainChunk
from conftest import TZ_HEADER, auth


@pytest.fixture(autouse=True)
def _isolated_uploads_and_otp(app, tmp_path, monkeypatch):
    acc_repo.clear_otp_store()
    monkeypatch.setitem(app.config, "UPLOAD_DIR", str(tmp_path / "uploads"))
    yield
    acc_repo.clear_otp_store()


def _login_user(client, phone):
    code = client.post("/api/v1/account/otp/send", json={"phone": phone}, headers=TZ_HEADER).get_json()["data"]["dev_code"]
    return client.post("/api/v1/account/login", json={"phone": phone, "code": code}, headers=TZ_HEADER).get_json()["data"]


def _make_docx_bytes(paragraphs):
    buf = io.BytesIO()
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", xml.encode("utf-8"))
    return buf.getvalue()


def _upload(client, tok, filename, content_bytes, subject_tag=None):
    data = {"file": (io.BytesIO(content_bytes), filename)}
    if subject_tag is not None:
        data["subject_tag"] = subject_tag
    return client.post(
        "/api/v1/brain/files",
        data=data,
        content_type="multipart/form-data",
        headers=auth(tok),
    )


def test_upload_txt_docx_pdf_image_parse_dedupe_and_failed_retry(client):
    """支持 txt/docx/pdf/png 上传解析切片；同用户同 hash 去重 409；不同用户互不影响；失败可重试。"""
    u1 = _login_user(client, "13610000001")
    u2 = _login_user(client, "13610000002")
    t1, t2 = u1["access_token"], u2["access_token"]

    # 1. 多切片 TXT
    txt_bytes = ("高数微积分重点定理：拉格朗日中值定理与泰勒展开。" * 30).encode("utf-8")
    r_txt = _upload(client, t1, "高数笔记.txt", txt_bytes, subject_tag="高数")
    assert r_txt.status_code == 201
    f_txt = r_txt.get_json()["data"]
    assert f_txt["file_type"] == "txt"
    assert f_txt["parse_status"] == "ok"
    assert f_txt["subject_tag"] == "高数"
    assert "拉格朗日中值定理" in f_txt["summary"]

    detail = client.get(f"/api/v1/brain/files/{f_txt['id']}", headers=auth(t1)).get_json()["data"]
    assert len(detail["chunks"]) >= 2
    assert detail["chunks"][0]["seq"] == 0

    # 同用户重复上传同内容 → 409 FILE_DUPLICATE
    dup = _upload(client, t1, "重命名副本.txt", txt_bytes, subject_tag="高数")
    assert dup.status_code == 409 and dup.get_json()["error"]["code"] == "FILE_DUPLICATE"

    # 另一用户上传同内容 → 允许（hash 去重按 user_id 隔离）
    other_ok = _upload(client, t2, "高数笔记.txt", txt_bytes, subject_tag="高数")
    assert other_ok.status_code == 201

    # 2. DOCX 真解析
    docx_bytes = _make_docx_bytes(["线性代数第一讲：矩阵秩与线性相关性", "第二讲：特征值分解"])
    r_docx = _upload(client, t1, "线代讲义.docx", docx_bytes, subject_tag="高数")
    assert r_docx.status_code == 201
    d_docx = client.get(f"/api/v1/brain/files/{r_docx.get_json()['data']['id']}", headers=auth(t1)).get_json()["data"]
    assert d_docx["file_type"] == "word" and d_docx["parse_status"] == "ok"
    assert "特征值分解" in d_docx["chunks"][0]["content"]

    # 3. 合法 PDF 与 PNG
    pdf_bytes = b"%PDF-1.4\n1 0 obj\n(Linear Algebra Notes)\nendobj\n%%EOF"
    r_pdf = _upload(client, t1, "真题.pdf", pdf_bytes, subject_tag="英语")
    assert r_pdf.status_code == 201 and r_pdf.get_json()["data"]["parse_status"] == "ok"

    png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRfake-body"
    r_png = _upload(client, t1, "公式图.png", png_bytes, subject_tag="编程")
    assert r_png.status_code == 201 and r_png.get_json()["data"]["parse_status"] == "ok"

    # 4. 损坏 PDF → parse_status='failed'，同 hash 再次上传可触发重试而非 409
    bad_pdf = b"not-a-valid-pdf-header"
    r_fail = _upload(client, t1, "坏文件.pdf", bad_pdf)
    assert r_fail.status_code == 201 and r_fail.get_json()["data"]["parse_status"] == "failed"
    r_retry = _upload(client, t1, "坏文件.pdf", bad_pdf)
    assert r_retry.status_code == 201 and r_retry.get_json()["data"]["id"] == r_fail.get_json()["data"]["id"]


def test_upload_validation_and_413_too_large(app, client, monkeypatch):
    """缺文件 / 非法格式 / 空文件返回 422；超大返回 413 FILE_TOO_LARGE。"""
    tok = _login_user(client, "13610000003")["access_token"]

    no_file = client.post("/api/v1/brain/files", data={}, content_type="multipart/form-data", headers=auth(tok))
    assert no_file.status_code == 422 and no_file.get_json()["error"]["code"] == "VALIDATION_ERROR"

    bad_ext = _upload(client, tok, "script.exe", b"mz-data")
    assert bad_ext.status_code == 422 and bad_ext.get_json()["error"]["code"] == "VALIDATION_ERROR"

    empty = _upload(client, tok, "empty.txt", b"")
    assert empty.status_code == 422 and empty.get_json()["error"]["code"] == "VALIDATION_ERROR"

    monkeypatch.setitem(app.config, "BRAIN_MAX_FILE_BYTES", 16)
    big = _upload(client, tok, "big.txt", b"a" * 32)
    assert big.status_code == 413 and big.get_json()["error"]["code"] == "FILE_TOO_LARGE"


def test_upload_async_parse_transitions_to_ok(tmp_path):
    """开启 BRAIN_ASYNC_PARSE=True 时，后台线程池完成解析并写入 brain_chunk（parsing -> ok）。"""
    db_file = tmp_path / "async_brain.db"

    class AsyncBrainConfig(TestingConfig):
        SQLALCHEMY_DATABASE_URI = "sqlite:///" + db_file.as_posix()
        UPLOAD_DIR = str(tmp_path / "async_uploads")
        CREATE_ALL = True
        BRAIN_ASYNC_PARSE = True

    async_app = create_app(AsyncBrainConfig)
    c = async_app.test_client()
    tok = _login_user(c, "13610000004")["access_token"]

    resp = _upload(c, tok, "异步测试.txt", "异步解析生成切片验证内容。".encode("utf-8"), subject_tag="高数")
    assert resp.status_code == 201
    fid = resp.get_json()["data"]["id"]
    assert resp.get_json()["data"]["parse_status"] in ("parsing", "ok")

    final = None
    for _ in range(40):
        detail = c.get(f"/api/v1/brain/files/{fid}", headers=auth(tok)).get_json()["data"]
        if detail["parse_status"] == "ok":
            final = detail
            break
        time.sleep(0.05)

    with async_app.app_context():
        db.session.remove()
        db.engine.dispose()

    assert final is not None
    assert final["parse_status"] == "ok"
    assert final["chunks"] and "异步解析生成切片" in final["chunks"][0]["content"]


def test_list_files_filters_pagination_and_isolation(client):
    """BRN-05：关键词/类型/科目筛选、分页与跨用户隔离（他人详情 404）。"""
    t1 = _login_user(client, "13610000005")["access_token"]
    t2 = _login_user(client, "13610000006")["access_token"]

    f1 = _upload(client, t1, "英语作文模板.txt", "考研英语大小作文万能句型".encode("utf-8"), subject_tag="英语").get_json()["data"]
    _upload(client, t1, "高数错题.pdf", b"%PDF-1.4\n(Calculus)\n%%EOF", subject_tag="高数")
    _upload(client, t1, "英语阅读精读.txt", "长难句结构拆分技巧".encode("utf-8"), subject_tag="英语")

    all_res = client.get("/api/v1/brain/files?page=1&page_size=2", headers=auth(t1)).get_json()["data"]
    assert all_res["total"] == 3 and len(all_res["items"]) == 2 and all_res["page"] == 1

    p2 = client.get("/api/v1/brain/files?page=2&page_size=2", headers=auth(t1)).get_json()["data"]
    assert p2["total"] == 3 and len(p2["items"]) == 1

    by_subj = client.get("/api/v1/brain/files?subject_tag=英语&file_type=txt", headers=auth(t1)).get_json()["data"]
    assert by_subj["total"] == 2

    by_kw = client.get("/api/v1/brain/files?keyword=作文", headers=auth(t1)).get_json()["data"]
    assert by_kw["total"] == 1 and by_kw["items"][0]["id"] == f1["id"]

    # 跨用户隔离
    u2_list = client.get("/api/v1/brain/files", headers=auth(t2)).get_json()["data"]
    assert u2_list["total"] == 0 and u2_list["items"] == []
    assert client.get(f"/api/v1/brain/files/{f1['id']}", headers=auth(t2)).status_code == 404


def test_notes_create_detail_chunks_validation_and_isolation(app, client):
    """BRN-02：Markdown 笔记创建/详情/切片写入、超 2 万字与非法标签 422、跨用户 404。"""
    t1 = _login_user(client, "13610000007")["access_token"]
    t2 = _login_user(client, "13610000008")["access_token"]

    for bad_payload in (
        {"title": "   ", "content_md": "内容"},
        {"title": "标题", "content_md": "   "},
        {"title": "超长", "content_md": "字" * 20001},
        {"title": "非法标签", "content_md": "正文", "tags": [123]},
    ):
        r = client.post("/api/v1/brain/notes", json=bad_payload, headers=auth(t1))
        assert r.status_code == 422 and r.get_json()["error"]["code"] == "VALIDATION_ERROR"

    created = client.post(
        "/api/v1/brain/notes",
        json={"title": "  定积分换元法  ", "content_md": "# 核心公式\n令 $x = a\\sin t$", "tags": ["高数", "微积分", "高数"]},
        headers=auth(t1),
    )
    assert created.status_code == 201
    note = created.get_json()["data"]
    assert note["title"] == "定积分换元法"
    assert note["tags"] == ["高数", "微积分"]
    assert note["version"] == 1

    detail = client.get(f"/api/v1/brain/notes/{note['id']}", headers=auth(t1))
    assert detail.status_code == 200 and detail.get_json()["data"]["content_md"] == note["content_md"]

    with app.app_context():
        cnt = db.session.query(BrainChunk).filter_by(source_type="note", source_id=note["id"]).count()
        assert cnt == 1

    assert client.get(f"/api/v1/brain/notes/{note['id']}", headers=auth(t2)).status_code == 404


def test_diaries_same_day_multiple_timeline_range_and_isolation(client):
    """BRN-03：同日多篇日记、日期倒序时间线、日期范围筛选与跨用户隔离。"""
    t1 = _login_user(client, "13610000009")["access_token"]
    t2 = _login_user(client, "13610000010")["access_token"]

    r1 = client.post("/api/v1/brain/diaries", json={"entry_date": "2026-12-09", "mood": "平静", "content": "背完两单元单词"}, headers=auth(t1))
    r2 = client.post("/api/v1/brain/diaries", json={"entry_date": "2026-12-11", "mood": "充实", "content": "上午做完高数真题"}, headers=auth(t1))
    r3 = client.post("/api/v1/brain/diaries", json={"entry_date": "2026-12-11", "mood": "开心", "content": "晚上复盘错题本"}, headers=auth(t1))
    assert r1.status_code == 201 and r2.status_code == 201 and r3.status_code == 201

    timeline = client.get("/api/v1/brain/diaries", headers=auth(t1)).get_json()["data"]
    assert timeline["total"] == 3
    assert [d["id"] for d in timeline["items"]] == [
        r3.get_json()["data"]["id"],
        r2.get_json()["data"]["id"],
        r1.get_json()["data"]["id"],
    ]

    ranged = client.get("/api/v1/brain/diaries?start_date=2026-12-11&end_date=2026-12-11", headers=auth(t1)).get_json()["data"]
    assert ranged["total"] == 2

    bad_range = client.get("/api/v1/brain/diaries?start_date=2026-12-12&end_date=2026-12-10", headers=auth(t1))
    assert bad_range.status_code == 422

    assert client.get("/api/v1/brain/diaries", headers=auth(t2)).get_json()["data"]["total"] == 0


def test_cross_module_get_linkable_resource_for_palace(app, client):
    """供 palace PLS-03/04 调用的跨模块只读归属校验：仅返回纯 dict，越权/缺失返回 None。"""
    u1 = _login_user(client, "13610000011")
    u2 = _login_user(client, "13610000012")
    t1 = u1["access_token"]
    uid1, uid2 = u1["user"]["id"], u2["user"]["id"]

    fid = _upload(client, t1, "政治大纲.txt", "马原唯物辩证法三大规律".encode("utf-8"), subject_tag="政治").get_json()["data"]["id"]
    nid = client.post("/api/v1/brain/notes", json={"title": "史纲时间轴", "content_md": "1921-1949 重要会议"}, headers=auth(t1)).get_json()["data"]["id"]

    with app.app_context():
        f_res = brain_service.get_linkable_resource(uid1, "file", fid)
        assert isinstance(f_res, dict) and f_res["type"] == "file" and f_res["title"] == "政治大纲.txt"
        assert "唯物辩证法" in f_res["content"]

        n_res = brain_service.get_linkable_resource(uid1, "note", nid)
        assert isinstance(n_res, dict) and n_res["type"] == "note" and n_res["title"] == "史纲时间轴"
        assert "1921-1949" in n_res["content"]

        # 越权、不存在、非法类型均返回 None
        assert brain_service.get_linkable_resource(uid2, "file", fid) is None
        assert brain_service.get_linkable_resource(uid2, "note", nid) is None
        assert brain_service.get_linkable_resource(uid1, "file", 999999) is None
        assert brain_service.get_linkable_resource(uid1, "wrong", fid) is None


def test_future_brain_endpoints_stay_501(client):
    """标「后续」的 BRN-06 (PATCH /notes/{id}) 与 BRN-04 (POST /chat) 保持 501。"""
    tok = _login_user(client, "13610000013")["access_token"]
    assert client.patch("/api/v1/brain/notes/1", json={"title": "改名"}, headers=auth(tok)).status_code == 501
    assert client.post("/api/v1/brain/chat", json={"question": "总结一下"}, headers=auth(tok)).status_code == 501
