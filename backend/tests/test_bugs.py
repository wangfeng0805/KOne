"""Bug intake and regression linking, with isolated Zentao transport."""

import httpx
import pytest
from fastapi import HTTPException
from types import SimpleNamespace
from pathlib import Path

from test_core import client
from app.config import settings
from app.db import SessionLocal
from app.models import Attachment, User
from app.services import bugs, external_docs as ext, cases

BASE = "https://company.test/zentao/"
URL = BASE + "bug-view-123.html"
REF = dict(url=URL, library_id=1, project="试点项目")
FACTS = dict(title="退款重复", steps="连续提交", actual="扣款两次", expected="扣款一次", story_id="485")


@pytest.fixture
def transport(monkeypatch):
    for key, val in [("BASE_URL", BASE), ("ACCOUNT", "fixture"), ("PASSWORD", "fixture")]:
        monkeypatch.setattr(settings, "ZENTAO_" + key, val)
    paths = []

    def handler(req):
        paths.append(req.url.path)
        assert req.url.host == "company.test"
        if req.url.path.endswith("api-getSessionID.json"):
            return httpx.Response(200, json={"sessionID": "fixture"})
        if req.url.path.endswith("user-login.json"):
            return httpx.Response(200, json={"status": "success"})
        if req.url.path.endswith("bug-view-123.json"):
            return httpx.Response(
                200,
                json={
                    "bug": dict(
                        id="123",
                        title="退款重复",
                        story=485,
                        openedBuild="v1.0",
                        steps="<p>[步骤]</p><p>连续提交</p><p>[结果] 扣款两次</p><p>[期望] 扣款一次</p>",
                        files={"16": dict(id=16, title="说明.txt", size=4)},
                    )
                },
            )
        if req.url.path.endswith("bugs/124"):
            return httpx.Response(200, json=dict(id=124, title="空预期", steps="误报"))
        if req.url.path.endswith("file-download-16-click.html"):
            return httpx.Response(200, content=b"demo")
        return httpx.Response(404)

    monkeypatch.setattr(ext, "_transport", httpx.MockTransport(handler))
    return paths


def test_bug_preview(client, transport):
    for bad in [
        BASE + "story-view-123.html",
        "https://other.test/bug-view-123.html",
        BASE + "other/bug-view-123.html",
        BASE + "index.php?m=story&f=view&bugID=123",
    ]:
        assert client.post("/api/bugs/preview", json=dict(REF, url=bad)).status_code == 400
    assert not transport
    reply = client.post("/api/bugs/preview", json=REF)
    assert reply.status_code == 200, reply.text
    p = reply.json()
    assert p["bug_id"] == 123
    assert all(p["facts"][key] == v for key, v in FACTS.items())
    assert p["facts"]["version"] == "v1.0"
    assert p["files"][0]["file_id"] == 16
    q = dict(REF, url=BASE + "index.php?m=bug&f=view&bugID=124&session=ignored")
    b = client.post("/api/bugs/preview", json=q).json()
    assert b["facts"]["expected"] == "" and b["facts"]["steps"] == "误报"
    assert "ignored" not in b["url"]
    assert not any("download" in u for u in transport)


def test_bug_explicit_and_pinned_files(client, transport):
    body = dict(REF, facts=FACTS)
    assert client.post("/api/bugs/source", json=body).status_code == 422
    body["confirmed"] = True
    for unsafe in ["", FACTS["actual"]]:
        failed = client.post("/api/bugs/source", json=dict(body, facts=dict(FACTS, expected=unsafe)))
        assert failed.status_code == 422
    assert (
        client.post(
            "/api/bugs/source", json=dict(body, files=[{"file_id": 88, "name": "fake", "bytes": 4}])
        ).status_code
        == 409
    )
    assert not any("download" in u for u in transport)
    payload = client.post("/api/bugs/preview", json=REF).json()
    reply = client.post("/api/bugs/source", json=dict(body, files=payload["files"]))
    assert reply.status_code == 200, reply.text
    ids = reply.json()["attachment_ids"]
    assert len(ids) == 2 and sum("download" in u for u in transport) == 1
    with SessionLocal() as db:
        a = db.get(Attachment, ids[0])
        assert a.source_url == URL and a.source_type == "zentao_bug"
        assert db.get(Attachment, ids[1]).kind == "attachment"
        assert FACTS["actual"] not in a.extracted_text and FACTS["expected"] in a.extracted_text
        assert FACTS["actual"] in Path(a.stored_path).read_text()
        assert bugs.source_bug(db, a.uploaded_by, ids, library_id=1, project=REF["project"]) == 123
        for source in [dict(library_id=1, project="错项目"), dict(library_id=2, project=REF["project"])]:
            with pytest.raises(HTTPException):
                bugs.source_bug(db, a.uploaded_by, ids, **source)
        assert bugs.source_bug(db, a.uploaded_by, ids) == 123
        with pytest.raises(HTTPException):
            bugs.source_bug(db, "other-user", ids)


def test_bug_manual_link_scopes_and_revision(client, transport, monkeypatch):
    monkeypatch.setattr(settings, "ZENTAO_ACCOUNT", "")
    p = client.post("/api/bugs/preview", json=REF).json()
    assert p["warning"] and p["bug_id"] == 123
    ids = client.post("/api/bugs/source", json=dict(REF, facts=FACTS, confirmed=True)).json()[
        "attachment_ids"
    ]
    assert not transport
    new = lambda scope: client.post(
        "/api/cases", json=dict(title="同一退款", projects=[scope], tags=["原有"], bug_ids="BUG-1230")
    ).json()["id"]
    cid, other = new(REF["project"]), new("其他项目")
    body = dict(REF, confirmed=True, case_id=cid, revision=1)
    assert client.post("/api/bugs/link", json=dict(body, case_id=other)).status_code == 409
    lookup = dict(REF, facts=FACTS, case_id=other)
    assert not client.post("/api/bugs/compare", json=lookup).json()["items"]
    assert client.post("/api/bugs/compare", json=dict(lookup, case_id=cid)).json()["items"][0]["id"] == cid
    assert not client.post("/api/bugs/compare", json=dict(lookup, project="")).json()["items"]
    assert client.post("/api/bugs/link", json=dict(body, revision=2)).status_code == 409
    assert not any(c["id"] == cid for c in p["linked"])
    for _ in range(2):
        assert client.post("/api/bugs/link", json=body).json()["revision"] == 2
    case = client.get(f"/api/cases/{cid}").json()
    assert "BUG-1230" in case["bug_ids"] and "BUG-123" in case["bug_ids"].split(",")
    assert set(case["tags"]) >= {"原有", "线上漏测"}
    assert cid in [c["id"] for c in client.post("/api/bugs/preview", json=REF).json()["linked"]]
    assert cid not in [
        c["id"]
        for c in client.post("/api/bugs/preview", json=dict(REF, project="其他项目")).json()["linked"]
    ]
    with SessionLocal() as db:
        actor = db.query(User).filter_by(username="admin").one()
        job = SimpleNamespace(
            owner=actor.username,
            state=dict(attachment_ids=ids, library_id=1, project=REF["project"], bug_id=123),
        )
        assert bugs.link_reuse(db, job, cid, 2, actor).id == cid
        data = dict(
            library_id=1,
            projects=[REF["project"]],
            title="退款重复",
            steps=[{"step": "再试", "expected": "不会多扣"}],
        )
        with pytest.raises(HTTPException):
            bugs.prepare_draft(db, job, dict(data, steps=[dict(step="提交", expected=FACTS["actual"])]))
        bugs.prepare_draft(db, job, data)
        assert data["bug_ids"] == "BUG-123" and "485" in data["requirement_ids"]
        assert "线上漏测" in data["tags"]
        cases.create_case(db, data, actor.username)
        with pytest.raises(HTTPException) as exc:
            bugs.prepare_draft(db, job, data)
        assert exc.value.status_code == 409
        bugs.prepare_draft(db, job, {**data, "steps": [{"step": "新场景", "expected": "正确"}]})
        job.state["bug_id"] = 12
        with pytest.raises(HTTPException):
            bugs.prepare_draft(db, job, data)


def test_bug_admission_and_reentry(client, transport, monkeypatch):
    """The endpoint, matrix, fake generator and admission use the same saved scope."""
    from app.agent import loop
    from test_jobs import turn

    def fake_generate(*args, **kwargs):
        yield {
            "type": "card",
            "card": {
                "type": "case_drafts",
                "items": [
                    {
                        "title": "重试仅退一笔",
                        "point_ids": ["T01"],
                        "precondition": "已付款",
                        "steps": [{"step": FACTS["steps"], "expected": FACTS["expected"]}],
                    }
                ],
            },
        }

    key = dict(REF, project="项目乙")
    source = client.post("/api/bugs/source", json=dict(key, facts=FACTS, confirmed=True)).json()
    assert (
        client.post("/api/chat/stream", json={**source, "new_job": True, "project": "项目甲"}).status_code
        == 409
    )
    job, _ = turn(client, new_job=True, project=key["project"], **source)
    _, cards = turn(client, job_id=job, card_action={"type": "confirm_generation"})
    card = cards[0]
    points = card["items"]
    assert FACTS["expected"] in points[0]["point"] and FACTS["actual"] not in points[0]["point"]
    monkeypatch.setattr(loop, "run_chat", fake_generate)
    _, cards = turn(
        client,
        job_id=job,
        card_action=dict(type="confirm_coverage", items=points, revision=card["revision"]),
    )
    drafts = next(c["items"] for c in cards if c["type"] == "case_drafts")
    payload = dict(job_id=job, drafts=drafts)
    reply = client.post("/api/drafts/accept", json=payload)
    assert reply.status_code == 200, reply.text
    cid = reply.json()["created"][0]
    assert client.post("/api/drafts/accept", json=payload).json()["created"] == []
    case = client.get(f"/api/cases/{cid}").json()
    assert case["bug_ids"] == "BUG-123" and case["projects"] == [key["project"]]
    assert "线上漏测" in case["tags"] and len(case["attachments"]) == 1
    assert cid in [c["id"] for c in client.post("/api/bugs/preview", json=key).json()["linked"]]
    rows = client.post("/api/bugs/compare", json=dict(key, facts=dict(FACTS, title=case["title"]))).json()[
        "items"
    ]
    assert rows[0]["id"] == cid


def test_bug_reuse_updates_pinned_revision(client, transport):
    from test_jobs import turn

    scope = dict(REF, project="客户 / 甲")
    source = client.post("/api/bugs/source", json=dict(scope, facts=FACTS, confirmed=True)).json()
    with SessionLocal() as db:
        att = db.get(Attachment, source["attachment_ids"][0])
        title = att.extracted_text
    step = dict(step=FACTS["steps"], expected=FACTS["expected"])
    cid = client.post("/api/cases", json=dict(title=title, steps=[step], projects=["客户/甲"])).json()["id"]
    job, _ = turn(client, new_job=True, project=scope["project"], **source)
    _, cards = turn(client, job_id=job, card_action=dict(type="confirm_generation"))
    card = cards[0]
    point = card["items"][0]
    assert point["case_id"] == cid
    point.update(selected=True, action="复用")
    turn(
        client,
        job_id=job,
        card_action=dict(type="confirm_coverage", items=card["items"], revision=card["revision"]),
    )
    refreshed = client.get("/api/jobs/" + job).json()
    assert refreshed["status"] == "completed"
    row = client.get(f"/api/cases/{cid}").json()
    assert row["revision"] == 2 and row["bug_ids"] == "BUG-123" and "线上漏测" in row["tags"]
    matrix = next(c for m in refreshed["messages"] for c in m["cards"] if c["type"] == "coverage")
    assert matrix["items"][0]["references"][0]["revision"] == row["revision"]
