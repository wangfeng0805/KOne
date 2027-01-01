"""Exercise the production API against test_core's temporary data directory."""
import json
import pytest

from test_core import client, _fake_external


def story_fixture(text="", library_id=1, drafts=None):
    """Seed the server's post-read state without external tracker or network calls."""
    from app.db import SessionLocal
    from app.models import Attachment
    from app.services import jobs
    url = "https://lengliwh.chandao.net/story-view-4482.html"
    with SessionLocal() as db:
        title = text or "关联资料"
        att = Attachment(source_type="zentao_story", source_url=url, filename="禅道需求 #4482 " + title,
                         stored_path="test-story", extracted_text=text or "允许上传图片", uploaded_by="admin")
        db.add(att)
        db.flush()
        job = jobs.story_job(db, "admin", dict(
            base_url="https://lengliwh.chandao.net/", story=dict(id=4482, title=title, url=url),
            sources=[dict(source_type="zentao_story", url=url, attachment_id=att.id, status="ok")],
            attachment_ids=[att.id], tasks=[], meta={"requirement_ids": "#4482"}))
        if drafts:
            job.state["library_id"] = library_id
            job.status = "drafts"
            for i, d in enumerate(drafts):
                d.update(draft_id=f"fixture-{i}", point_ids=["T01"])
            jobs.append(job, "草稿", [dict(type="case_drafts",items=drafts)])
        db.commit()
        return job.id


def story_turn(client, message="", **kwargs):
    return turn(client, job_id=story_fixture(message), **kwargs)


def turn(client, **payload):
    res = client.post("/api/chat/stream", json=payload)
    assert res.status_code == 200, res.text
    events = [json.loads(line[5:]) for line in res.text.splitlines() if line.startswith("data:")]
    assert not [e for e in events if e["type"] == "error"], events
    return events[0]["job_id"], [e["card"] for e in events if e["type"] == "card"]


def checked_coverage(client, card, *, save=False):
    """Review the actual offline suggestions through the same API as the matrix UI."""
    url = f"/api/jobs/{card['job_id']}/matrix"
    payload = dict(items=card["items"], revision=card["revision"])
    if save:
        result = client.post(url, json=payload)
        assert result.status_code == 200, result.text
        saved = result.json()
        payload = dict(items=saved["items"], revision=saved["revision"])
    ack = client.post(url + "/recovery", json=dict(payload, action="ack", basis="已对照本轮原文逐项核对测试点与选择"))
    assert ack.status_code == 200, ack.text
    checked = ack.json()
    assert not checked["recovery"]["reason"]
    return dict(type="confirm_coverage", items=checked["items"], revision=checked["revision"])


def test_workflow(client, monkeypatch):
    from app.agent import loop

    def fake_chat(*args, **kwargs):
        yield {"type": "card", "card": {"type": "case_drafts", "items": [
            {"draft_id": "d1", "title": "仅本批", "steps": [{"step": "提交", "expected": "成功"}],
             "point_ids": ["T01", "T02"]}]}}

    ids = []
    for name in ("批次甲", "批次乙"):
        aid = client.post("/api/attachments", files={"file": (name+".txt", name+"允许上传图片")}).json()["id"]
        jid, cards = story_turn(client, attachment_ids=[aid], session_id="same")
        assert cards[0]["attachment_ids"][-1] == aid and len(cards[0]["attachment_ids"]) == 2
        ids.append(jid)
    assert ids[0] != ids[1]
    _, cards = turn(client, job_id=jid, card_action={"type": "confirm_generation", "hierarchy": {"product": "测试"}})
    assert cards[0]["type"] == "coverage" and "批次乙" in str(cards[0]["items"]) and "批次甲" not in str(cards[0]["items"])
    monkeypatch.setattr(loop, "run_chat", fake_chat)
    _, cards = turn(client, job_id=jid, card_action=checked_coverage(client, cards[0]))
    stored = client.get("/api/jobs/"+jid).json()
    assert stored["status"] == "drafts"
    drafts = next(c for c in cards if c["type"] == "case_drafts")["items"]
    data = {"job_id": jid, "drafts": drafts}
    first = client.post("/api/drafts/accept", json=data).json()["created"]
    assert len(first) == 1
    assert client.post("/api/drafts/accept", json=data).json()["created"] == []
    assert client.get("/api/jobs/"+jid).json()["status"] == "completed"
    assert client.post("/api/drafts/accept", json=dict(data, job_id=ids[0])).status_code == 409


def test_story_confirmation(client, monkeypatch):
    from app.config import settings
    from app.services import external_docs
    monkeypatch.setattr(external_docs, "_transport", _fake_external())
    monkeypatch.setattr(settings, "ZENTAO_BASE_URL", "https://lengliwh.chandao.net/")
    for k, v in {"ZENTAO_ACCOUNT":"qa", "ZENTAO_PASSWORD":"pwd", "YUQUE_TOKEN":"yq-token",
                 "FEISHU_APP_ID":"cli","FEISHU_APP_SECRET":"sec","FIGMA_TOKEN":"bad"}.items():
        monkeypatch.setattr(settings, k, v)
    r = client.post("/api/zentao/story", json={"url":"https://lengliwh.chandao.net/execution-storyView-4853-2.html"}).json()
    jid = r["job_id"]
    assert client.get("/api/jobs/"+jid).json()["status"] == "tasks"
    req = dict(base_url=r["base_url"], job_id=jid, story_id=4853, task_ids=[12340])
    assert client.post("/api/zentao/tasks",json=dict(req,task_ids=[9999])).status_code == 409
    response = client.post("/api/zentao/tasks",json=req).json()
    _, cards = turn(client,job_id=jid,attachment_ids=r["attachment_ids"]+response["attachment_ids"])
    assert cards[0]["meta"]["requirement_ids"] == "#4853"
    assert cards[0]["attachment_ids"] == r["attachment_ids"]+response["attachment_ids"]
    text = client.get("/api/jobs/"+jid).json()["messages"][1]["text"]
    assert "PRD 文档：" + r["meta"]["prd_doc"] in text
    assert "研发设计文档：" + response["meta"]["design_doc"] in text
    assert "研发任务（Task）#12340：" in text and "研发需求（Story）#4853：" in text


def test_task_discovery_waits_for_confirmation(monkeypatch):
    from app.services.zentao import ZentaoClient
    from types import SimpleNamespace
    client = object.__new__(ZentaoClient)
    client.base = "https://example.org/"
    client.session_param = {}
    client.client = SimpleNamespace(get=lambda *a, **kw: SimpleNamespace(text="task-view-12340.html"))
    monkeypatch.setattr(client, "get_task", lambda tid: pytest.fail("task fetched before confirmation"))
    assert client._scrape_task_ids(4853)[0]["id"] == 12340

def test_retry_keeps_finished_points_and_discard(client, monkeypatch):
    from app.agent import loop
    from app.services import jobs
    from app.db import SessionLocal
    from app.api.chat import recover_interrupted

    jid, _ = story_turn(client, message="上传图片")
    monkeypatch.setattr(jobs, "build_coverage", lambda *a: [
        dict(id=key, dimension="功能", point=key, selected=True, action="新增")
        for key in ("T01", "T02")])
    _, cards = turn(client, job_id=jid, card_action={"type": "confirm_generation"})
    calls = []

    def partial(*args, **kwargs):
        calls.append(args[2])
        key = "T01" if len(calls) == 1 else "T02"
        yield {"type": "card", "card": {"type": "case_drafts", "items": [
            dict(title=key, point_ids=[key], steps=[{"step": "提交", "expected": "成功"}])]}}
    monkeypatch.setattr(loop, "run_chat", partial)
    response = client.post("/api/chat/stream", json={"job_id": jid, "card_action": checked_coverage(client, cards[0])})
    assert "T02" in response.text
    assert client.get("/api/jobs/"+jid).json()["retryable"]
    with SessionLocal() as db:
        job = jobs.load(db, "admin", jid)
        job.status = "generating"
        db.commit()
        recover_interrupted(db)
    _, cards = turn(client, job_id=jid, card_action={"type": "retry"})
    assert "T01" not in calls[-1]
    assert len(cards[0]["items"]) == 2
    for draft in cards[0]["items"]:
        assert client.post(f"/api/jobs/{jid}/discard", json={"draft_id":draft["draft_id"]}).is_success
    assert client.get("/api/jobs/"+jid).json()["status"] == "completed"


def test_text_requirement_survives_scope_confirmation(monkeypatch):
    from app.services import coverage
    assert "10MB" in str(coverage._sources(None,"admin",[],{"selected_scopes":["文件大小"]},"只允许10MB"))


def test_story_task_without_documents(client, monkeypatch):
    from app.config import settings
    from app.services import external_docs
    from app.db import SessionLocal
    from app.models import GenerationJob
    base = "https://lengliwh.chandao.net/"
    monkeypatch.setattr(external_docs, "_transport", _fake_external())
    monkeypatch.setattr(external_docs, "extract_links", lambda *args: [])
    monkeypatch.setattr(settings, "ZENTAO_BASE_URL", base)
    monkeypatch.setattr(settings, "ZENTAO_ACCOUNT", "qa")
    monkeypatch.setattr(settings, "ZENTAO_PASSWORD", "pwd")
    url = base + "story-view-4853.html"
    task = base + "task-view-12340.html"
    story = client.post("/api/zentao/story", json={"url": url}).json()
    jid = story["job_id"]
    tasks = client.post("/api/zentao/tasks", json=dict(base_url=base, job_id=jid, story_id=4853, task_ids=[12340])).json()
    assert story["meta"]["prd_doc"] == tasks["meta"]["design_doc"] == ""
    assert story["sources"][0]["kind"] == tasks["sources"][0]["kind"] == "attachment"
    _, cards = turn(client, job_id=jid, message="保留补充要求", attachment_ids=story["attachment_ids"]+tasks["attachment_ids"])
    assert not cards[0]["meta"]["prd_doc"] and not cards[0]["meta"]["design_doc"]
    path = "/api/jobs/" + jid
    text = client.get(path).json()["messages"][1]["text"]
    assert "研发需求（Story）#4853：" + url in text and "研发任务（Task）#12340：" + task in text
    assert "12268" not in text and "文档" not in text and text.endswith("保留补充要求")
    # Emulate a snapshot saved by the original browser, then reopen it.
    legacy = ("请基于禅道需求 #4853「图片上传改造」及关联的 1 个研发任务，结合已读取的需求描述、关联文档、任务描述与设计文档，"
              "先弹出确认卡片让我确认归属菜单、版本与待定问题，再批量生成测试用例。\n研发需求ID：#4853\n"
              f"Prod文档：{url}\n研发设计文档：{task}\n补充要求：保留补充要求")
    with SessionLocal() as db:
        job = db.get(GenerationJob, jid)
        msgs = job.state["messages"]
        msgs[1]["text"] = legacy
        for i in (0, 2):
            msgs[i]["cards"][0]["meta"].update(prd_doc=url, design_doc=task)
        job.state = dict(job.state, message=legacy)
        db.commit()
    reopened = client.get(path).json()["messages"]
    assert reopened[1]["text"] == text
    assert all(not c["meta"]["prd_doc"] and not c["meta"]["design_doc"]
               for m in reopened for c in m["cards"] if "meta" in c)
    with SessionLocal() as db:
        assert db.get(GenerationJob, jid).state["message"] == legacy


def test_work_item_links_are_separate_from_real_documents():
    from app.services.zentao import split_references
    base = "https://lengliwh.chandao.net/"
    url = base + "execution-storyView-4482-748.html"
    task = base + "task-view-11407.html"
    doc = "https://www.yuque.com/example/spec/task-view-123"
    result = split_references(url + "；" + doc, task + "；技术设计.pdf")
    assert result == dict(story_urls=[url], task_urls=[task], prd_doc=doc, design_doc="技术设计.pdf")


def test_case_work_items_do_not_populate_documents(client):
    from app.db import SessionLocal
    from app.api.cases import _bind_attachments
    from app.models import Attachment
    from app.services import cases
    base = "https://lengliwh.chandao.net/"
    story, task = base + "story-view-4482.html", base + "task-view-11407.html"
    with SessionLocal() as db:
        case = cases.create_case(db, dict(library_id=1, title="独立来源", requirement_ids="#4482"), "admin")
        for source, kind, url in (("zentao_story", "prd", story), ("zentao_task", "design", task)):
            a = Attachment(kind=kind, filename=source, source_type=source, source_url=url, stored_path=source, uploaded_by="admin")
            db.add(a)
            db.flush()
            _bind_attachments(db, case, [a.id], owner="admin")
        assert not case.prd_doc and not case.design_doc
        db.flush()
        db.refresh(case)
        case.prd_doc, case.design_doc = story, task
        view = cases.to_dict(case)
        assert view["story_urls"] == [story] and view["task_urls"] == [task]
        assert view["prd_doc"] == view["design_doc"] == ""
        assert case.prd_doc == story and case.design_doc == task


def test_legacy_story_command_is_not_sent_to_chat(client, monkeypatch):
    from app.api import chat
    from app.db import SessionLocal
    from app.models import GenerationJob
    monkeypatch.setattr(chat.dispatch, "reserve_question", lambda *a: pytest.fail("ordinary chat started"))
    with SessionLocal() as db:
        before = db.query(GenerationJob).count()
    response = client.post("/api/chat/stream", json={
        "message": "用例编写 禅道号4482", "card_action": {"type": "question"}})
    assert response.status_code == 422
    assert "已识别禅道研发需求 #4482" in response.json()["detail"]
    assert "读取内容" in response.json()["detail"]
    with SessionLocal() as db:
        assert db.query(GenerationJob).count() == before


def test_only_tracker_can_start_analysis(client):
    from app.db import SessionLocal
    from app.models import GenerationJob
    aid = client.post("/api/attachments", files={"file": ("需求.txt", "测试内容")}).json()["id"]
    with SessionLocal() as db:
        before = db.query(GenerationJob).count()
    for payload in (
        {"new_job": True, "message": "次卡支持转赠"},
        {"new_job": True, "message": "请分析 https://www.yuque.com/team/book/doc"},
        {"new_job": True, "attachment_ids": [aid]},
        {"attachment_ids": [aid]}, {"card_action": {"type": "confirm_generation"}},
        {"message": "生成测试用例"},
    ):
        response = client.post("/api/chat/stream", json=payload)
        assert response.status_code == 422 and "禅道" in response.json()["detail"]
    assert client.post("/api/drafts/accept", json={"drafts": [{"title": "通过文字创建"}]}).status_code == 422
    question = client.post("/api/chat/stream", json={"message": "查找已有用例"})
    assert question.status_code == 200 and "decision_card" not in question.text
    with SessionLocal() as db:
        assert db.query(GenerationJob).count() == before


@pytest.mark.parametrize("path", ["requirement-view-5971.html", "task-view-11407.html",
                                  "epic-view-123.html", "product-view-122.html", "task-view-1.html?storyID=2",
                                  "index.php?m=task&f=view&taskID=1&storyID=2",
                                  "index.php?m=requirement&f=view&storyID=5971"])
def test_non_story_link_is_rejected_before_read(client, monkeypatch, path):
    from app.config import settings
    from app.services import external_docs
    monkeypatch.setattr(external_docs, "_transport", _fake_external())
    monkeypatch.setattr(settings, "ZENTAO_BASE_URL", "https://lengliwh.chandao.net/")
    res = client.post("/api/zentao/story", json={"url": settings.ZENTAO_BASE_URL + path})
    assert res.status_code == 400 and "Story" in res.json()["detail"]
