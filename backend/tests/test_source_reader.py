"""Only the cited and still-authorized version may open. Use the disposable test database."""
from app.ai_platform import gateway
from app.db import SessionLocal
from app.models import Attachment, EnterpriseSource
from test_core import client
from test_delegate import detail, queue
from test_design_assist import publish
from test_enterprise import offline
from test_execution_trace import _member
from test_home_prd_job import submit
from test_home_shelf import account
from test_job_process import events, timeline
from test_jobs import story_fixture
from test_knowledge_acl import TEXT, add, grant
from test_object_images import bucket
from test_process_sources import sources


def test_job_preview_rechecks_owner_version_and_scope(client, bucket):
    key = publish("次卡转赠成功后检查持有人身份，联系 qa@example.org", knowledge_type="业务说明")
    jid = submit(client).json()["job_id"]
    aid = detail(client, jid)["messages"][0]["cards"][0]["attachment_ids"][0]
    rows = timeline(events(client, job_id=jid, attachment_ids=[aid], design_sources=["knowledge"]))
    assert rows == detail(client, jid)["messages"][-1]["process"]
    refs = sources(rows)
    prd = next(r["reader"] for r in refs if r["kind"] == "prd")
    doc = next(r["reader"] for r in refs if r["kind"] == "knowledge" and r["id"].startswith(f"ek:{key}:"))
    other = _member()
    for url, expected in [(prd, "原持有人不得核销"), (doc, "检查持有人身份")]:
        result = client.get(url)
        assert result.is_success and "no-store" in result.headers["Cache-Control"]
        assert expected in result.json()["body_text"]
        assert "example.org" not in result.text and "example.invalid" not in result.text
        assert client.get(url, headers=other).status_code == 404
        assert client.get(url.rsplit("/", 1)[0] + "/-1").status_code == 404
    with SessionLocal() as db:
        db.get(EnterpriseSource, key).allow_ai = False
        db.get(Attachment, aid).extracted_text = "替换正文"
        db.commit()
    for url in [prd, doc]:
        result = client.get(url)
        assert result.status_code in (404, 409)
        assert "替换正文" not in result.text and "持有人" not in result.text


def test_zentao_text_is_read_only_in_the_original_job(client):
    jid = story_fixture("允许离线核销时撤销入场")
    rows = timeline(events(client, job_id=jid))
    link = next(r["reader"] for r in sources(rows) if r["kind"] == "story")
    assert "允许离线核销" in client.get(link).json()["body_text"]
    new_job = story_fixture("其他范围测试")
    assert client.get(link.replace(jid, new_job)).status_code == 404


def test_personal_call_stable_position_before_and_after_persist(client, monkeypatch):
    auth, uid = account(client, "reader_call_pm", "PM")
    doc = add(client, monkeypatch)
    prefix = f"ek:{doc['id']}:1:"
    version = grant(client, uid)
    with gateway.track("reader_call_pm") as runs:
        with gateway.meter("local", "fixture", "product.answer", "test", ["bad", prefix+"1"]):
            root = "/api/platform/my-activity"
            row = client.get(root, headers=auth).json()["running"][0]
            path = f"{root}/{row['id']}/sources"
            item, = client.get(path, headers=auth).json()["sources"]
            assert item["reader"] == path+"/1"
            assert TEXT in client.get(item["reader"], headers=auth).json()["body_text"]
            assert client.get(path+"/0", headers=auth).status_code == 404
    assert client.get(item["reader"]).status_code == 404
    result = client.get(item["reader"], headers=auth)
    assert TEXT in result.json()["body_text"] and "no-store" in result.headers["Cache-Control"]
    grant(client, uid, "none", revision=version)
    denied = client.get(item["reader"], headers=auth)
    assert denied.status_code == 404 and "no-store" in denied.headers["Cache-Control"]


def test_live_step_uses_utf16_position_in_redacted_text_and_stops_when_detached(client):
    from app.models import GenerationJob
    from app.services import job_process, process_sources

    prefix = "联系 qa@example.org 🧾\n" + "阅读材料 " * 2000
    text = prefix + "目标段落：原路退款。"
    job_id = story_fixture("附件")
    sent = []
    with SessionLocal() as db, job_process.capture(sent.append, "admin", job_id):
        job = db.get(GenerationJob, job_id)
        sid = job.state["attachment_ids"][0]
        db.get(Attachment, sid).extracted_text = text
        db.commit()
        pin = process_sources.document(job, sid, location=f"字符 {1+len(prefix)}–{len(text)}")
        job_process.mark("分段核对", sources=process_sources.collect(db, job, "read", [pin]))
        link = sent[0]["event"]["sources"][0]["reader"]
        running = client.get(f"/api/jobs/{job_id}/process").json()["running_process"]
        assert sources(running)[0]["reader"] == link
        data = client.get(link).json()
        assert "example.org" not in data["body_text"] and "_pins" not in str(data)
        raw = data["body_text"].encode("utf-16-le")
        assert raw[data["offset"] * 2:].decode("utf-16-le").startswith("目标段落")
    assert client.get(link).status_code == 404


def test_preconfirmation_story_does_not_follow_same_id_or_open_unverifiable_legacy(client, queue):
    from app.models import GenerationJob
    from app.services import jobs
    from test_personal_story import submit as read_story

    jid = read_story(client, note="SECRET")
    queue.pop()()
    def story():
        rows = detail(client, jid)["messages"][-1]["process"]
        return next(s for s in sources(rows) if s["kind"] == "story")
    link = story()["reader"]
    result = client.get(link)
    assert "展示可用场次" in result.json()["body_text"]
    assert "SECRET" not in result.text and "chandao.net" not in result.text
    with SessionLocal() as db:
        job = db.get(GenerationJob, jid)
        db.get(Attachment, job.state["attachment_ids"][0]).extracted_text = "另一份资料"
        db.commit()
        assert client.get(link).status_code == 404
        for group in job.state["process_sources"].values():
            for pin in group["pins"]:
                pin.pop("snapshot", None)
        jobs.save(job)
        db.commit()
    assert "reader" not in story() and story()["unavailable"] == "未记录原版本"
    assert client.get(link).status_code == 404
