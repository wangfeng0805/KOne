"""ZenTao inline evidence and empty acceptance criteria, without network access."""
from types import SimpleNamespace

import httpx
import pytest

from test_core import client
from app.config import settings
from app.db import SessionLocal
from app.models import Attachment
from app.services import coverage, external_docs, matrix
from app.services.zentao import ZentaoClient


@pytest.fixture
def tracker(monkeypatch):
    monkeypatch.setattr(settings, "ZENTAO_BASE_URL", "https://example.chandao.net/zentao/")
    monkeypatch.setattr(settings, "ZENTAO_ACCOUNT", "fixture")
    monkeypatch.setattr(settings, "ZENTAO_PASSWORD", "fixture")
    monkeypatch.setattr(ZentaoClient, "login", lambda self: None)
    monkeypatch.setattr(external_docs, "ocr_image_bytes", lambda data: f"识别结果 {data.decode()}")
    monkeypatch.setattr(external_docs, "_transport", httpx.MockTransport(lambda r: pytest.fail("unexpected download")))
    attempts = []
    def download(self, file_id):
        attempts.append(file_id)
        return str(file_id).encode()
    monkeypatch.setattr(ZentaoClient, "download_file", download)
    return attempts


def test_legacy_and_query_inline_order_attachment_exclusion_and_limit(tracker):
    html = """
        <img src='/pi.php?m=file&amp;f=read&amp;t=png&amp;fileID=34223'>
        <img src='file-read-34223.png'>
        <img src="index.php?FileID=1&f=read&m=file">
        <img src="https://example.chandao.net/zentao/file-read-2.jpg">
        <IMG SRC=pi.php?fileID=3&m=file&f=read&t=png>
        <img src='file-read-4.html'>
    """
    with ZentaoClient(settings.ZENTAO_BASE_URL) as zc:
        result = zc.ocr_inline_images(html, attachments=[{"id": "1"}], limit=3)
    assert tracker == [34223, 2, 3]
    assert result == ("[正文图片1 识别文字]\n识别结果 34223\n\n[正文图片2 识别文字]\n识别结果 2\n\n"
                      "[正文图片3 识别文字]\n识别结果 3")


def test_foreign_malformed_and_non_file_images_are_ignored(tracker):
    html = """
        <img src='https://external.example/file-read-1.png'>
        <img src='//external.example/pi.php?m=file&f=read&fileID=2'>
        <img src='http://example.chandao.net/zentao/file-read-3.png'>
        <img src='https://example.chandao.net:8000/file-read-4.png'>
        <img src='?ref=file-read-5.png'>
        <img src='index.php?m=file&f=read&fileID=-6'>
        <img src='pi.php?m=user&f=read&fileID=7'>
        <img src='pi.php?m=file&f=read&fileID=8&fileID=9'>
        <img src='pi.php?m=file&f=remove&fileID=10'>
        <img data-src='file-read-11.png'>
        <img src='https://[invalid/file-read-12.png'>
        <a href='file-read-13.png'>附件</a>
    """
    with ZentaoClient(settings.ZENTAO_BASE_URL) as zc:
        assert not zc.ocr_inline_images(html)
    assert tracker == []


def test_query_fallback_uses_only_configured_session_and_trusted_file_params(client, monkeypatch):
    calls = []
    def respond(request):
        assert request.url.host == "example.chandao.net"
        calls.append(request.url.path)
        if request.url.path == "/zentao/pi.php":
            assert dict(request.url.params) == dict(m="file", f="read", t="png", fileID="7", sid="ours")
            return httpx.Response(200, content=b"image", headers={"content-type": "image/png"})
        return httpx.Response(404)
    monkeypatch.setattr(settings, "ZENTAO_ACCOUNT", "fixture")
    monkeypatch.setattr(settings, "ZENTAO_PASSWORD", "fixture")
    monkeypatch.setattr(external_docs, "_transport", httpx.MockTransport(respond))
    monkeypatch.setattr(external_docs, "ocr_image_bytes", lambda data: data.decode())
    zc = ZentaoClient("https://example.chandao.net/zentao/")
    zc.session_param = {"sid": "ours"}
    try:
        text = zc.ocr_inline_images('<img src="pi.php?m=file&f=read&t=png&fileID=7&redirect=other&sid=theirs">')
    finally:
        zc.close()
    assert "image" in text
    assert calls == ["/zentao/file-download-7-click.html", "/zentao/file-read-7.html", "/zentao/pi.php"]


@pytest.mark.parametrize("verify", ["", "<p><br></p>&nbsp;", "（空）", "支付后展示成功"])
def test_story_keeps_image_text_without_fake_acceptance(client, tracker, monkeypatch, verify):
    def story(self, sid, execution_id):
        return self._story_out(dict(id=sid, title="外部对接", verify=verify,
            spec='<p>配置项</p><img src="/pi.php?m=file&f=read&t=png&fileID=34223">'), "", "", [])
    monkeypatch.setattr(ZentaoClient, "get_story", story)
    result = client.post("/api/zentao/story", json={"url": "4482"}).json()
    with SessionLocal() as db:
        body = db.get(Attachment, result["attachment_ids"][0]).extracted_text
    assert "识别结果 34223" in body
    if verify == "支付后展示成功":
        assert "## 验收标准\n支付后展示成功" in body
    else:
        assert "## 验收标准" not in body


def test_existing_empty_acceptance_is_not_an_extra_analysis_window(client):
    # 24 complete lines put the old empty acceptance placeholder on its own page.
    body = "\n".join(f"配置字段{i}" for i in range(24))
    with SessionLocal() as db:
        att = Attachment(source_type="zentao_story", uploaded_by="admin", stored_path="fixture",
                         filename="需求", extracted_text=body + "\n\n## 验收标准\n（空）")
        db.add(att)
        db.flush()
        job = SimpleNamespace(owner="admin", state=dict(attachment_ids=[att.id], confirmed={}, message=""))
        assert matrix._windows(job, db) == [(att.id, "需求", 0, len(body), body)]
        assert coverage._sources(db, job.owner, [att.id], {}, "")[att.id][1] == body
        att.extracted_text = body + "\n\n## 验收标准\n客户完成付款"
        assert matrix._windows(job, db)[-1][-1].endswith("客户完成付款")
        att.extracted_text = ""
        assert matrix._windows(job, db) == [(att.id, "需求", 0, 0, "")]


def test_credential_aliases_and_ocr_privacy_before_storage(client, tracker, monkeypatch):
    from pathlib import Path

    def block(env):
        return (f"<p>| Display name | {env} |</p><p>| Application (client) ID | id-{env} |</p>"
                "<p>| Directory (tenant) ID | shared-tenant |</p><p>| Client Secret (Expires) | 2030-05-31 |</p>"
                f"<p>| Value | private-{env} |</p><p>| Secret ID | ref-{env} |</p><p>| Permission | Mail.Send |</p>")

    image = '<img src="/pi.php?m=file&f=read&t=png&fileID=7">'
    sample_ocr = """From: Staff One
Date: Friday
To: Staff Two <two@example.invalid>
Staff Three
Cc: Staff Four
Subject： RE: mailbox change
1. SMTP server hostname and port
SMTP Hostname: smtp.examp1e.invalid
Port: 587
2. Encryption method
Encryption Method: STARTTLS
3. Authentication credentials
OAuth2
4. Confirmation that SMTP AUTH is enabled
Confirm enabled
Best regards,
Staff Five
Phone: 555-1234"""
    monkeypatch.setattr(external_docs, "ocr_image_bytes", lambda data: sample_ocr)
    monkeypatch.setattr(ZentaoClient, "get_story", lambda self, sid, eid: self._story_out(
        dict(id=sid, title="邮件", spec=block("uat") + block("prod") + image, verify="通知 qa@example.invalid"),
        "", "", [dict(id=1234)]))
    monkeypatch.setattr(ZentaoClient, "get_task", lambda self, tid: dict(
        id=tid, name="开发", desc=block("uat") + image, assignedTo="Staff Six"))
    story = client.post("/api/zentao/story", json={"url": "4482"}).json()
    tasks = client.post("/api/zentao/tasks", json=dict(job_id=story["job_id"], base_url=story["base_url"],
                                                      story_id=4482, task_ids=[1234])).json()
    with SessionLocal() as db:
        for body, count in ((story, 2), (tasks, 1)):
            att = db.get(Attachment, body["attachment_ids"][0])
            for txt in (att.extracted_text, Path(att.stored_path).read_text()):
                for word in ("shared-tenant", "id-uat", "id-prod", "ref-uat", "ref-prod", "private-",
                             "Staff", "@", "555-1234", "mailbox change"):
                    assert word not in txt
                assert txt.count("【已脱敏标识2】") == count
                assert txt.count("【已脱敏标识") == count * 3 and txt.count("【已脱敏密钥") == count
                assert "【已脱敏密钥3】" in txt
                for word in ("smtp.examp1e.invalid", "587", "STARTTLS", "OAuth2", "Confirm enabled",
                             "2030-05-31", "Mail.Send"):
                    assert word in txt


def test_value_column_is_only_secret_in_credential_context():
    from app.services.zentao import redact_source
    result = redact_source("Client ID: app-a\nClient Secret: private-a\n\n| Value | 12 |\n"
                           "## 普通字段\n| Value | 显示名称 |\n通知 admin@example.invalid")
    assert "private-a" not in result and "app-a" not in result
    assert "| Value | 12 |" in result and "| Value | 显示名称 |" in result
    assert "admin@example.invalid" not in result


def test_redaction_also_covers_repeated_secret_and_multiple_ocr_messages():
    from app.services.zentao import redact_source
    ocr = """[正文图片1 识别文字]
From: Staff A
Subject: credentials
SMTP enabled
From: Staff B
To: Staff C
Subject: more
Port: 587
Regards,
Staff D
[正文图片2 识别文字]
Secret ID: testing-id
Client Secret (Expires): 2028-01-01
Value: same-sensitive-field
"""
    txt = redact_source("Client Secret: same-sensitive-field\n请核实 same-sensitive-field", ocr)
    assert "Staff" not in txt and "same-sensitive-field" not in txt
    assert "SMTP enabled" in txt and "Port: 587" in txt and "2028-01-01" in txt
    assert txt.count("【已脱敏密钥1】") == 3


def test_metadata_echoes_are_masked_before_local_copy_or_response(client, tracker, monkeypatch):
    from pathlib import Path

    identifier = "10101010-abcd-1010-abcd-abcdef010101"
    secret = "synthetic-private-value"
    spec = f"<p>| Client ID | {identifier} |</p><p>| Client Secret | {secret} |</p>"
    monkeypatch.setattr(ZentaoClient, "get_story", lambda self, sid, eid: self._story_out(
        dict(id=sid, title=f"邮件 {identifier}", spec=spec,
             files=[dict(id=11, title=f"{secret}.txt")]), "", "", [dict(id=1234, name=secret)]))
    monkeypatch.setattr(ZentaoClient, "get_task", lambda self, tid: dict(
        id=tid, name=f"核对 {identifier}", desc=spec, files=[dict(id=12, title=f"{secret}.txt")]))
    story = client.post("/api/zentao/story", json={"url": "448200"}).json()
    tasks = client.post("/api/zentao/tasks", json=dict(job_id=story["job_id"], base_url=story["base_url"],
                                                      story_id=448200, task_ids=[1234])).json()
    with SessionLocal() as db:
        for payload in (story, tasks):
            att = db.get(Attachment, payload["attachment_ids"][0])
            result = str((payload, att.filename, att.extracted_text, Path(att.stored_path).read_text()))
            assert identifier not in result and secret not in result


def test_sensitive_embedded_links_are_not_fetched_or_saved(client, tracker, monkeypatch):
    from app.models import GenerationJob
    from pathlib import Path

    visible = "https://example.invalid/doc?view=short"
    links = [visible, "https://example.invalid/doc?client_secret=demo-non-secret",
             "https://example.feishu.cn/wiki/ShouldSkip?client_secret=demo-non-secret",
             "https://example.feishu.cn/wiki/Encoded?%63lient_secret=demo-encoded",
             "https://example.feishu.cn/wiki/Copy?ref=demo-from-text"]
    spec = "<p>Client Secret: demo-from-text</p>" + "".join(f'<a href="{u}">链接</a>' for u in links)
    monkeypatch.setattr(ZentaoClient, "get_story", lambda self, sid, eid: self._story_out(
        dict(id=sid, title="邮件", spec=spec), "", "", [dict(id=1212, name="邮件")]))
    monkeypatch.setattr(ZentaoClient, "get_task", lambda self, tid: dict(id=tid, name="核对", desc=spec))
    seen = []
    monkeypatch.setattr(external_docs, "fetch_link", lambda db, user, url, *a, **kw: seen.append(url) or [])
    story = client.post("/api/zentao/story", json={"url": "448201"}).json()
    assert not seen
    tasks = client.post("/api/zentao/tasks", json=dict(job_id=story["job_id"], base_url=story["base_url"],
                                                      story_id=448201, task_ids=[1212])).json()
    assert not seen
    with SessionLocal() as db:
        job = db.get(GenerationJob, story["job_id"])
        for payload in (story, tasks):
            assert visible in [s["url"] for s in payload["sources"]]
            att = db.get(Attachment, payload["attachment_ids"][0])
            result = str((payload, job.state, att.extracted_text, Path(att.stored_path).read_text()))
            assert all(secret not in result for secret in ("demo-non-secret", "demo-encoded", "demo-from-text"))


def test_archived_story_does_not_import_sensitive_link(client, tracker, monkeypatch):
    from app.models import ArchiveDocument

    urls = ["https://example.feishu.cn/wiki/BlockedTest?client_secret=demo-non-secret",
            "https://example.feishu.cn/wiki/NormalTest"]
    spec = "".join(f'<a href="{u}">文档</a>' for u in urls)
    monkeypatch.setattr(ZentaoClient, "get_story", lambda self, sid, eid: self._story_out(
        dict(id=sid, title="邮件", spec=spec), "", "", []))
    seen = []
    monkeypatch.setattr(external_docs, "fetch_feishu",
                        lambda url: seen.append(url) or {"title": "测试", "text": "确认发信权限"})
    reply = client.post("/api/enterprise/archive/import-links",
                        json={"library_id": 1, "urls": ["#448202", urls[0]], "auto_promote": False})
    assert reply.is_success and "demo-non-secret" not in reply.text
    assert seen == [urls[1]]
    with SessionLocal() as db:
        row = db.query(ArchiveDocument).filter_by(source_key="zentao:story:448202").one()
        assert "demo-non-secret" not in row.body_text and urls[1] in row.body_text


def test_link_card_guard_also_handles_unprojected_input():
    from app.api.zentao import _link_sources

    link = "https://example.invalid/doc?client_secret=demo-non-secret"
    with SessionLocal() as db:
        rows = _link_sources(db, "fixture", [link], "tracker.invalid", "prd", "测试")
    assert rows[0]["status"] == "skipped" and not rows[0]["url"]
    assert "demo-non-secret" not in str(rows)
