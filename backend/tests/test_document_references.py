from test_core import client, _fake_external
from test_jobs import checked_coverage, turn, story_turn


def test_document_lists_exclude_work_items():
    from app.services.zentao import split_references
    story = "https://lengliwh.chandao.net/story-view-4482.html"
    task = "https://lengliwh.chandao.net/task-view-11407.html"
    doc = "https://www.yuque.com/example/spec/task-view-123?a=1;b=2"
    assert split_references(
        f" PRD #4482.pdf\r\n#4482；Story ID: 4482\n{doc}\n{story}；{doc}",
        f"{task}\nTASK-11407\n11407\n设计一； 设计二 ；设计一",
    ) == dict(story_urls=[story], task_urls=[task], prd_doc=f"PRD #4482.pdf；{doc}", design_doc="设计一；设计二")


def test_confirmed_lists_survive_generation_and_acceptance(client, monkeypatch):
    from app.agent import loop

    def fake_chat(*args, **kwargs):
        yield {"type": "card", "card": {"type": "case_drafts", "items": [
            {"title": "文档确认", "steps": [{"step": "提交", "expected": "成功"}],
             "prd_doc": "Story ID: 4482", "design_doc": "不应恢复", "point_ids": ["T01"]}]}}

    ids = []
    for name, kind in (("甲", "prd"), ("乙", "prd"), ("丙", "prd"), ("丁", "prd"),
                       ("接口", "design"), ("流程", "design")):
        ids.append(client.post("/api/attachments", data={"kind": kind},
                               files={"file": (name + ".txt", "允许上传图片")}).json()["id"])
    jid, cards = story_turn(client, attachment_ids=ids[::-1])
    meta = cards[0]["meta"]
    assert meta["prd_doc"] == "丁.txt；丙.txt；乙.txt；甲.txt"
    assert meta["design_doc"] == "流程.txt；接口.txt"
    meta.update(prd_doc="手动添加\n甲.txt；甲.txt\n#4482", design_doc="", requirement_ids="#4482")
    _, cards = turn(client, job_id=jid, card_action={"type": "confirm_generation", "meta": meta})
    points = cards[0]["items"]
    for point in points:
        point["selected"] = point["id"] == "T01"
    monkeypatch.setattr(loop, "run_chat", fake_chat)
    _, cards = turn(client, job_id=jid, card_action=checked_coverage(client, cards[0], save=True))
    drafts = next(c for c in cards if c["type"] == "case_drafts")["items"]
    assert drafts[0]["prd_doc"] == "手动添加；甲.txt" and drafts[0]["design_doc"] == ""
    case_id = client.post("/api/drafts/accept", json={"job_id": jid, "drafts": drafts}).json()["created"][0]
    saved = client.get(f"/api/cases/{case_id}").json()
    assert saved["prd_doc"] == "手动添加；甲.txt" and saved["design_doc"] == ""
    assert saved["requirement_ids"] == "#4482"


def test_story_and_task_documents_keep_extra_uploads(client, monkeypatch):
    from app.config import settings
    from app.services import external_docs
    monkeypatch.setattr(external_docs, "_transport", _fake_external())
    for key, value in dict(ZENTAO_BASE_URL="https://lengliwh.chandao.net/", ZENTAO_ACCOUNT="qa",
                           ZENTAO_PASSWORD="pwd", YUQUE_TOKEN="yq-token", FEISHU_APP_ID="cli",
                           FEISHU_APP_SECRET="sec", FIGMA_TOKEN="bad").items():
        monkeypatch.setattr(settings, key, value)
    story = client.post("/api/zentao/story", json={"url": "4853"}).json()
    jid = story["job_id"]
    tasks = client.post("/api/zentao/tasks", json=dict(job_id=jid, base_url=story["base_url"],
                                                       story_id=4853, task_ids=[12340])).json()
    ids = [client.post("/api/attachments", data={"kind": kind},
                       files={"file": (kind + ".txt", "补充要求")}).json()["id"] for kind in ("prd", "design")]
    _, cards = turn(client, job_id=jid, attachment_ids=story["attachment_ids"] + tasks["attachment_ids"] + ids)
    meta = cards[0]["meta"]
    assert meta["requirement_ids"] == "#4853"
    assert "yuque.com" in meta["prd_doc"] and meta["prd_doc"] == story["meta"]["prd_doc"] + "；prd.txt"
    assert "feishu.cn" in meta["design_doc"] and meta["design_doc"] == tasks["meta"]["design_doc"] + "；design.txt"


def test_edit_multiple_documents_and_upload_without_truncation(client):
    path = "/api/cases"
    body = dict(title="多份文档", requirement_ids="#4482", prd_doc="甲\n乙；甲", design_doc="概要设计")
    case_id = client.post(path, json=body).json()["id"]
    path += f"/{case_id}"
    for name in ("接口.txt", "鉴权.txt", "接口.txt"):
        assert client.post(path + "/attachments", files={"file": (name, "说明")},
                           data={"kind": "design"}).status_code == 200
    stored = client.get(path).json()
    assert stored["prd_doc"] == "甲；乙" and stored["design_doc"] == "概要设计；接口.txt；鉴权.txt"
    body.update(expected_revision=stored["revision"], prd_doc="甲\n" + "乙" * 1023)
    assert client.put(path, json=body).status_code == 422
    assert client.get(path).json()["prd_doc"] == "甲；乙"
    body.update(prd_doc="丙\n丁", design_doc="接口设计\n数据库设计")
    assert client.put(path, json=body).status_code == 200
    edited = client.get(path).json()
    assert edited["prd_doc"] == "丙；丁" and edited["design_doc"] == "接口设计；数据库设计"
    assert edited["requirement_ids"] == "#4482"


def test_confirm_generation_accepts_uploaded_prd_and_design_docs(client):
    jid, cards = story_turn(client)
    decision = cards[0]
    prd_id = client.post("/api/attachments", data={"kind": "prd"},
                         files={"file": ("补充PRD.txt", "支持扫码核销与超时自动取消")}).json()["id"]
    design_id = client.post("/api/attachments", data={"kind": "design"},
                            files={"file": ("接口设计.txt", "POST /api/parking/sync 返回 code=0")}).json()["id"]
    meta = dict(decision["meta"], prd_doc="补充PRD.txt", design_doc="接口设计.txt")
    att_ids = list(decision["attachment_ids"]) + [prd_id, design_id]
    _, next_cards = turn(client, job_id=jid, attachment_ids=att_ids,
                         card_action={"type": "confirm_generation", "meta": meta, "attachment_ids": att_ids})
    assert next_cards and next_cards[0]["type"] == "coverage"
    saved = client.get(f"/api/jobs/{jid}").json()
    saved_decision = next(c for m in saved["messages"] for c in m.get("cards", []) if c["type"] == "decision_card")
    assert prd_id in saved_decision["attachment_ids"] and design_id in saved_decision["attachment_ids"]
    assert "补充PRD.txt" in saved_decision["meta"]["prd_doc"]
    assert "接口设计.txt" in saved_decision["meta"]["design_doc"]
