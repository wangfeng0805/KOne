"""Synthetic product questions. Keep learner grants and streaming milestones independent."""
import asyncio
import base64
import json
from threading import Event
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient

from app.ai_platform import gateway
from app.ai_platform.model_mode import current_mode
from app.db import SessionLocal
from app.main import app
from app.models import User, WorkEvent
from app.services.auth import create_token
from app.services import business_rules, enterprise, external_docs, llm, user_memory
from test_home_shelf import account
from test_core import client
from test_enterprise import FEISHU, offline, sync


ASK = "/api/platform/product"
LEARN = ASK + "/learn"
STREAM = {"Accept": "text/event-stream"}
QUESTION = {"question": "示例转赠时限"}


def events(response):
    assert response.status_code == 200, response.text
    assert response.headers["Content-Type"].startswith("text/event-stream")
    assert "no-store" in response.headers["Cache-Control"]
    assert response.headers["X-Accel-Buffering"] == "no"
    return [json.loads(line[6:]) for line in response.iter_lines() if line.startswith("data: ")]


@pytest.fixture
def source(client, monkeypatch):
    monkeypatch.setattr(llm, "chat_client", lambda: None)
    monkeypatch.setattr(external_docs, "fetch_feishu", lambda url: {
        "title": "示例转赠时限", "text": "示例转赠时限为 3 天 " + url[-1]})
    doc = sync(client, [FEISHU + "S"], allow_product=True, product="会员卡").json()["items"][0]
    assert client.put("/api/enterprise/access/document", json=dict(
        library_id=1, source_id=doc["id"], revision=doc["revision"], expected=0, level="public",
        allow_cloud=False, allow_original=True, summary="")).is_success
    return doc


def test_stream_sends_milestones_before_completion_and_receipt_only_once(client, source, monkeypatch):
    """TestClient buffers responses, so observe ASGI body chunks while the model is blocked."""
    generated = Event()
    observed_modes = []
    monkeypatch.setattr(llm, "chat_client", lambda: object())
    monkeypatch.setattr(user_memory, "record_from_turn_async", lambda *args, **kwargs: None)

    def complete(client, key, **kwargs):
        observed_modes.append(current_mode())
        with gateway.meter("local", "example", key, "NEVER", kwargs["citations"]) as data:
            if not generated.wait(3):
                raise RuntimeError("no progress before completion")
            data.append(NS(choices=[NS(message=NS(content="3 天 [1]", reasoning_content="NEVER"))],
                           usage=NS(prompt_tokens=11, completion_tokens=4)))
            return data[0]

    monkeypatch.setattr(gateway, "complete", complete)
    req = client.build_request("POST", ASK, json=QUESTION, headers={**STREAM, "X-AI-Mode": "local"})
    parts = []

    async def run():
        body = [req.content]

        async def receive():
            if body:
                return {"type": "http.request", "body": body.pop(), "more_body": False}
            await asyncio.Event().wait()

        async def send(message):
            if message["type"] == "http.response.body" and message.get("body"):
                part = json.loads(message["body"].decode().removeprefix("data: "))
                parts.append(part)
                if part.get("stage") == "generate":
                    generated.set()

        await app({"type": "http", "http_version": "1.1", "method": "POST", "path": ASK,
                   "headers": [(k.lower(), v) for k, v in req.headers.raw], "query_string": b"",
                   "scheme": "http", "client": ("127.0.0.1", 8900), "server": ("localhost", 80)},
                  receive, send)

    with SessionLocal() as db:
        before = db.query(WorkEvent).filter_by(actor="admin", kind="model").count()
    asyncio.run(run())
    assert observed_modes == ["local"]
    assert [e["stage"] for e in parts[:-1]] == ["scope", "retrieve", "evidence", "generate", "verify", "complete"]
    elapsed = [e["elapsed_ms"] for e in parts[:-1]]
    assert elapsed == sorted(elapsed)
    assert "NEVER" not in str(parts) and QUESTION["question"] not in str(parts[:-1])
    done = parts[-1]
    assert done["type"] == "done" and done["result"]["mode"] == "model"
    receipt = json.loads(base64.b64decode(done["receipt"]))
    assert receipt["total"] == 1 and receipt["events"][0]["output_tokens"] == 4
    with SessionLocal() as db:
        assert db.query(WorkEvent).filter_by(actor="admin", kind="model").count() == before + 1


def test_stream_empty_extract_and_safe_error(client, source, monkeypatch):
    parts = events(client.post(ASK, json=QUESTION, headers=STREAM))
    assert parts[-1]["result"]["mode"] == "extract"
    assert not any(e.get("stage") == "generate" for e in parts)
    empty = events(client.post(ASK, json={**QUESTION, "domain": "未知领域"}, headers=STREAM))
    assert empty[-1]["result"]["mode"] == "empty" and not empty[-1]["result"]["sources"]
    assert not any(e.get("stage") == "generate" for e in empty)
    assert client.post(ASK, json={**QUESTION, "space_id": "not-found"}, headers=STREAM).status_code == 404

    def fail(*a, **kw):
        raise RuntimeError("NEVER")
    monkeypatch.setattr(enterprise, "retrieve", fail)
    failed = events(client.post(ASK, json=QUESTION, headers=STREAM))
    assert failed[-1]["type"] == "error" and failed[-1]["status"] == 500
    assert "NEVER" not in str(failed) and all(e["type"] != "done" for e in failed)


@pytest.mark.parametrize("url", [ASK, LEARN])
def test_stream_rechecks_grants_without_leaking_revoked_text(client, source, monkeypatch, url):
    def revoke(*args, **kwargs):
        with SessionLocal() as db:
            db.get(enterprise.Source, source["id"]).allow_product = False
            db.commit()
        return NS(choices=[NS(message=NS(content="NEVER [1]"))])

    monkeypatch.setattr(llm, "chat_client", lambda: object())
    monkeypatch.setattr(gateway, "complete", revoke)
    parts = events(client.post(url, json=QUESTION, headers=STREAM))
    assert parts[-1]["type"] == "error" and parts[-1]["status"] == 409
    assert not any(e["type"] == "done" for e in parts)
    assert "NEVER" not in str(parts) and "示例转赠时限" not in str(parts)


def test_standard_learning_is_read_only_and_separate_from_product(client, source, monkeypatch):
    with SessionLocal() as db:
        u = User(username="knowledge_reader", role="member", password_hash="unused")
        db.add(u)
        db.commit()
        auth = {"Authorization": "Bearer " + create_token(u)}
    assert client.post(LEARN, json=QUESTION, headers=auth).status_code == 403
    auth, _ = account(client, "product_learner", "DEV")
    with TestClient(app) as guest:
        assert guest.post(LEARN, json=QUESTION, headers=STREAM).status_code == 401
    assert client.post(ASK, json=QUESTION, headers={**auth, **STREAM}).status_code == 403
    for key in ("space_id", "product", "project", "module", "version", "knowledge_type", "domain", "environment"):
        assert client.post(LEARN, json={**QUESTION, key: "private"}, headers=auth).status_code == 422
    assert client.post(LEARN, json={**QUESTION, "standard_only": False}, headers=auth).status_code == 422
    sync(client, [FEISHU + "P"], allow_product=True, product="会员卡", project="private")
    sync(client, [FEISHU + "X"], allow_product=False, product="会员卡")
    sync(client, [FEISHU + "U"], allow_product=True)
    sync(client, [FEISHU + "I"], allow_product=True, product="会员卡")
    product_result = client.post(ASK, json=QUESTION).json()
    assert "private" in {s["project"] for s in product_result["sources"]}

    def forbidden(*a, **kw):
        pytest.fail("The public learning path cannot access rules or personal memories")
    monkeypatch.setattr(business_rules, "evidence", forbidden)
    monkeypatch.setattr(user_memory, "recall_for_prompt", forbidden)
    monkeypatch.setattr(user_memory, "record_from_turn_async", forbidden)
    monkeypatch.setattr(llm, "chat_client", lambda: object())
    monkeypatch.setattr(gateway, "complete", lambda *a, **kw: NS(choices=[NS(message=NS(content="3 天 [1]"))]))
    result = events(client.post(LEARN, json=QUESTION, headers={**auth, **STREAM}))[-1]["result"]
    assert result["mode"] == "model" and result["memories_used"] == 0
    assert [s["text"] for s in result["sources"]] == ["示例转赠时限为 3 天 S"]
    follow = dict(question="可以延长吗", conversation=result["conversation"])
    assert client.post(LEARN, json=follow, headers=auth).json()["mode"] == "model"
    assert client.post(LEARN, json=follow).status_code == 404
    assert client.post(LEARN, json={**QUESTION, "conversation": product_result["conversation"]}).status_code == 404
    own = client.post(LEARN, json=QUESTION).json()
    assert client.post(ASK, json={**QUESTION, "conversation": own["conversation"]}).status_code == 404
    assert "product" not in client.get("/api/platform", headers=auth).json()["agents"]
    with SessionLocal() as db:
        assert not db.query(WorkEvent).filter_by(actor="product_learner").first()


def test_product_attachment_preview(client, monkeypatch):
    from io import BytesIO
    from PIL import Image
    from app.services import doc_parser
    url = ASK + "/attachment"
    assert client.post(url, files={"file": ("rules.txt", "会员卡续期".encode())}).json()["text"] == "会员卡续期"
    assert client.post(url, files={"file": ("fake.png", b"invalid")}).status_code == 422
    img = BytesIO()
    Image.new("RGB", (60, 60)).save(img, "PNG")
    monkeypatch.setattr(doc_parser, "ocr_image", lambda path: "会员卡续期")
    assert client.post(url, files={"file": ("screen.png", img.getvalue())}).json()["text"] == "会员卡续期"
    assert client.post(ASK, json={"question":"如何续期", "attachment_text":"x"*12001}).status_code == 422
