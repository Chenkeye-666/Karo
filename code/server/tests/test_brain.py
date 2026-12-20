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
    assert f_txt["subject_tag"] == "数学"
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

    # 4. 损坏 PDF → parse_status='failed'，同 hash 重试不传 subject_tag 必须保留原科目，显式传参才更新
    bad_pdf = b"not-a-valid-pdf-header"
    r_fail = _upload(client, t1, "坏文件.pdf", bad_pdf, subject_tag="英语")
    assert r_fail.status_code == 201 and r_fail.get_json()["data"]["parse_status"] == "failed"
    assert r_fail.get_json()["data"]["subject_tag"] == "英语"
    r_retry_keep = _upload(client, t1, "坏文件.pdf", bad_pdf)
    assert r_retry_keep.status_code == 201
    assert r_retry_keep.get_json()["data"]["id"] == r_fail.get_json()["data"]["id"]
    assert r_retry_keep.get_json()["data"]["subject_tag"] == "英语"
    r_retry_update = _upload(client, t1, "坏文件.pdf", bad_pdf, subject_tag="高数")
    assert r_retry_update.status_code == 201
    assert r_retry_update.get_json()["data"]["id"] == r_fail.get_json()["data"]["id"]
    assert r_retry_update.get_json()["data"]["subject_tag"] == "数学"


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

    # 历史别名「高数」筛选与标准「数学」等价，且未知科目不误返回「未分类」
    assert client.get("/api/v1/brain/files?subject_tag=高数", headers=auth(t1)).get_json()["data"]["total"] == 1
    assert client.get("/api/v1/brain/files?subject_tag=数学", headers=auth(t1)).get_json()["data"]["total"] == 1
    _upload(client, t1, "无科目资料.txt", "随手记的资料".encode("utf-8"), subject_tag="火星文")
    assert client.get("/api/v1/brain/files?subject_tag=未分类", headers=auth(t1)).get_json()["data"]["total"] == 1
    assert client.get("/api/v1/brain/files?subject_tag=火星文", headers=auth(t1)).get_json()["data"]["total"] == 0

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
    """V0.2 5 个未实现 brain 端点（GET /notes、PATCH/DELETE /notes/{id}、DELETE /files/{id}、POST /chat）保持 501。"""
    tok = _login_user(client, "13610000013")["access_token"]
    assert client.get("/api/v1/brain/notes", headers=auth(tok)).status_code == 501
    assert client.delete("/api/v1/brain/files/1", headers=auth(tok)).status_code == 501
    assert client.patch("/api/v1/brain/notes/1", json={"title": "改名"}, headers=auth(tok)).status_code == 501
    assert client.delete("/api/v1/brain/notes/1", headers=auth(tok)).status_code == 501
    assert client.post("/api/v1/brain/chat", json={"question": "总结一下"}, headers=auth(tok)).status_code == 501


def test_brain_security_docx_bomb_filename_override_retry_and_like_escape(app, client, monkeypatch):
    """覆盖 DOCX 解压上限/DTD 拒收/嵌套<p>不重复、小程序 filename 透传、重试改 file_type、卡死恢复、LIKE 转义与大整数边界。"""
    from datetime import timedelta

    from app.modules.account.models import UserAccount
    from app.modules.brain.models import BrainFile, utcnow_naive

    u = _login_user(client, "13610000014")
    tok = u["access_token"]

    # 1. 小程序透传原始文件名 filename（即使 multipart 文件名是微信临时路径或无扩展名）
    form = {
        "file": (io.BytesIO("微信聊天里的复习资料".encode("utf-8")), "tmp_3a8b9c"),
        "filename": "C:\\Users\\Alice\\高数冲刺讲义.txt",
        "subject_tag": "高数",
    }
    r_wx = client.post("/api/v1/brain/files", data=form, content_type="multipart/form-data", headers=auth(tok))
    assert r_wx.status_code == 201
    f_wx = r_wx.get_json()["data"]
    assert f_wx["title"] == "高数冲刺讲义.txt"
    assert f_wx["file_type"] == "txt" and f_wx["parse_status"] == "ok"

    # 2. LIKE 通配符 % / _ 转义：搜索 "%" 不应命中普通文件
    wild = client.get("/api/v1/brain/files?keyword=%25", headers=auth(tok)).get_json()["data"]
    assert wild["total"] == 0

    # 3. DOCX 嵌套 <p> 不重复拼接 + 解压体积超限拒收 + DTD/ENTITY 拒收
    nested_xml = (
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>外层</w:t></w:r><w:p><w:r><w:t>内层唯一</w:t></w:r></w:p></w:p></w:body>"
        "</w:document>"
    )
    buf_nested = io.BytesIO()
    with zipfile.ZipFile(buf_nested, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", nested_xml.encode("utf-8"))
    r_nested = _upload(client, tok, "nested.docx", buf_nested.getvalue())
    assert r_nested.status_code == 201
    d_nested = client.get(f"/api/v1/brain/files/{r_nested.get_json()['data']['id']}", headers=auth(tok)).get_json()["data"]
    assert d_nested["parse_status"] == "ok"
    assert d_nested["chunks"][0]["content"].count("内层唯一") == 1

    monkeypatch.setitem(app.config, "BRAIN_MAX_DOCX_XML_BYTES", 64)
    bomb_bytes = _make_docx_bytes(["A" * 500])
    r_bomb = _upload(client, tok, "bomb.docx", bomb_bytes)
    assert r_bomb.status_code == 201 and r_bomb.get_json()["data"]["parse_status"] == "failed"
    monkeypatch.setitem(app.config, "BRAIN_MAX_DOCX_XML_BYTES", 10 * 1024 * 1024)

    dtd_buf = io.BytesIO()
    with zipfile.ZipFile(dtd_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", b'<!DOCTYPE foo [<!ENTITY x "y">]><w:document/>')
    r_dtd = _upload(client, tok, "dtd.docx", dtd_buf.getvalue())
    assert r_dtd.status_code == 201 and r_dtd.get_json()["data"]["parse_status"] == "failed"

    # 4. 错后缀上传失败后，同内容换正确后缀重传：file_type 同步更新为 txt 且 parse_status='ok'
    plain_bytes = "这是一段纯文本而非 PDF".encode("utf-8")
    r_wrong = _upload(client, tok, "错名.pdf", plain_bytes)
    assert r_wrong.status_code == 201 and r_wrong.get_json()["data"]["parse_status"] == "failed"
    r_fixed = _upload(client, tok, "正名.txt", plain_bytes)
    assert r_fixed.status_code == 201
    fixed_data = r_fixed.get_json()["data"]
    assert fixed_data["id"] == r_wrong.get_json()["data"]["id"]
    assert fixed_data["file_type"] == "txt" and fixed_data["parse_status"] == "ok"

    # 5. 超时卡死的 parsing 记录允许重新上传恢复
    with app.app_context():
        stuck = db.session.get(BrainFile, fixed_data["id"])
        stuck.parse_status = "parsing"
        stuck.created_at = utcnow_naive() - timedelta(minutes=10)
        db.session.commit()
    r_recover = _upload(client, tok, "正名.txt", plain_bytes)
    assert r_recover.status_code == 201 and r_recover.get_json()["data"]["parse_status"] == "ok"

    # 6. 图片魔数与扩展名匹配、.doc OLE2 魔数校验
    jpg_bytes = b"\xff\xd8\xff\xe0fake-jpeg-data"
    assert _upload(client, tok, "fake.png", jpg_bytes).get_json()["data"]["parse_status"] == "failed"
    assert _upload(client, tok, "real.jpg", jpg_bytes).get_json()["data"]["parse_status"] == "ok"
    assert _upload(client, tok, "bad.doc", b"not-ole2").get_json()["data"]["parse_status"] == "failed"
    assert _upload(client, tok, "good.doc", brain_service.OLE2_MAGIC + b"body").get_json()["data"]["parse_status"] == "ok"

    # 7. 大整数分页/路径 ID 边界与锁定用户 401
    assert client.get("/api/v1/brain/files?page=99999999999999999999", headers=auth(tok)).status_code == 422
    assert client.get("/api/v1/brain/files/99999999999999999999999", headers=auth(tok)).status_code == 404
    assert client.get("/api/v1/brain/notes/99999999999999999999999", headers=auth(tok)).status_code == 404

    with app.app_context():
        db.session.get(UserAccount, u["user"]["id"]).status = "locked"
        db.session.commit()
    assert client.get("/api/v1/brain/files", headers=auth(tok)).status_code == 401
