"""AC06. Draft acknowledgement and acceptance use the server's current evidence."""

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.api import chat
from app.db import SessionLocal
from app.models import Attachment, DraftReceipt, GenerationJob, Operation, Profile, User
from app.services import coverage, jobs, qa_model, self_review
from app.services.auth import create_token
from test_autonomy import card, verdict
from test_core import add_tester, client
from test_delegate import assign, detail, queue
from test_jobs import turn

ACCEPT = "/api/drafts/accept"
RULE = "展示可用场次"


@pytest.fixture
def reviewed(client, queue, monkeypatch):
    """Exercise actual delegation, matrix assembly, generation and draft review."""
    monkeypatch.setattr(jobs, "build_coverage", coverage.build_coverage)
    monkeypatch.setattr(coverage.llm, "chat_client", lambda: object())
    monkeypatch.setattr(qa_model, "ask", lambda task, payload: None)

    def extract(provider, scene, **kwargs):
        assert scene == "kasiqa.coverage"
        (source,) = json.loads(kwargs["messages"][-1]["content"])["sources"]
        point = dict(source_id=source["id"], quote=RULE, point=RULE)
        message = SimpleNamespace(content=json.dumps(dict(points=[point])))
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    monkeypatch.setattr(coverage.gateway, "complete", extract)

    def start(status):
        monkeypatch.setattr(
            self_review,
            "_ask",
            lambda payload: verdict(payload, ["核对过期场次如何展示"]) if status == "attention" else None,
        )
        key = assign(client)
        queue.pop()()
        result = detail(client, key)
        assert result["status"] == "drafts", result
        draft_card = card(result)
        assert draft_card["self_review"]["status"] == status
        return key, f"/api/jobs/{key}/review-ack", dict(job_id=key, drafts=draft_card["items"])

    return start


def change_source(key):
    # Neither the ID nor length changes. A same-sized replacement must invalidate the review.
    with SessionLocal() as db:
        (attachment_id,) = db.get(GenerationJob, key).state["attachment_ids"]
        doc = db.get(Attachment, attachment_id)
        before = doc.extracted_text
        doc.extracted_text = before.replace(RULE, "展示全部场次", 1)
        assert RULE in doc.extracted_text  # The explicit acceptance clause is unchanged.
        assert before != doc.extracted_text and len(before) == len(doc.extracted_text)
        db.commit()


@pytest.mark.parametrize("ack_first", [False, True])
def test_stale_source_blocks_ack_and_acceptance(client, reviewed, ack_first):
    key, ack, body = reviewed("attention")
    assert client.post(ACCEPT, json=body).status_code == 409
    if ack_first:
        assert client.post(ack, json={}).json() == {"acknowledged": True}
    change_source(key)
    if ack_first:
        assert client.post(ACCEPT, json=body).status_code == 409
    assert client.post(ack, json={}).status_code == 409
    assert card(detail(client, key))["self_review"]["acknowledged"] is ack_first
    with SessionLocal() as db:
        assert db.query(Operation).filter_by(action="核对自检问题", target=key).count() == int(ack_first)
        assert not db.query(DraftReceipt).filter_by(job_id=key).count()


def test_unavailable_review_stays_visible_and_can_be_accepted_manually(client, reviewed):
    key, ack, body = reviewed("unavailable")
    result = detail(client, key)
    assert "人工复核" in result["delegation"]["reason"]
    assert not card(result)["self_review"]["model_available"]
    assert client.post(ack, json={}).status_code == 409
    with SessionLocal() as db:
        assert not db.query(DraftReceipt).filter_by(job_id=key).count()
    assert len(client.post(ACCEPT, json=body).json()["created"]) == 1
    assert client.post(ACCEPT, json=body).json()["created"] == []
    assert card(detail(client, key))["self_review"]["status"] == "unavailable"


@pytest.mark.parametrize("segmented", [True, False])
def test_legacy_submitted_matrix_without_version_can_only_continue_if_unsegmented(
    client, reviewed, segmented
):
    key, ack, body = reviewed("attention")
    assert client.post(ack, json={}).json() == {"acknowledged": True}
    with SessionLocal() as db:
        job = db.get(GenerationJob, key)
        scope = jobs.card_of(job, "coverage")
        assert scope["_submitted"]
        scope.pop("_source_version")
        scope.pop("_needs_scope", None)
        scope.pop("_required_version", None)
        for part in scope["parts"]:
            part.pop("_attempts")
            part.pop("outcome")
        if not segmented:
            for name in ("parts", "cursor", "total_parts"):
                scope.pop(name)
        jobs.save(job)
        db.commit()
    assert card(detail(client, key))["items"] == body["drafts"]
    replay = client.post(ack, json={})
    accept = client.post(ACCEPT, json=body)
    if segmented:
        assert replay.status_code == accept.status_code == 409
        assert "重新分析" in accept.json()["detail"]
        with SessionLocal() as db:
            assert not db.query(DraftReceipt).filter_by(job_id=key).count()
    else:
        assert replay.json() == {"acknowledged": True}
        assert len(accept.json()["created"]) == 1


def test_revoked_qa_cannot_replay_ack_or_accept_reviewed_drafts(client, reviewed, monkeypatch):
    with SessionLocal() as db:
        user = User(username=uuid4().hex, password_hash="unused")
        add_tester(db, user)
        db.commit()
        uid = user.id
        monkeypatch.setitem(client.headers, "Authorization", "Bearer " + create_token(user))
    key, ack, body = reviewed("attention")
    assert client.post(ack, json={}).json() == {"acknowledged": True}
    with SessionLocal() as db:
        db.get(Profile, uid).jobs = ["PM"]
        db.commit()
    assert client.post(ack, json={}).status_code == 403
    assert client.post(ACCEPT, json=body).status_code == 403
    with SessionLocal() as db:
        assert db.get(GenerationJob, key).status == "drafts"
        assert not db.query(DraftReceipt).filter_by(job_id=key).count()


@pytest.mark.parametrize("stale", [False, True])
def test_matrix_recovery_does_not_ack_self_review_or_accept(client, queue, monkeypatch, stale):
    monkeypatch.setattr(jobs, "build_coverage", coverage.build_coverage)
    monkeypatch.setattr(coverage.llm, "chat_client", lambda: None)
    monkeypatch.setattr(self_review, "_ask", lambda payload: verdict(payload, ["核对过期场次"]))
    key = assign(client)
    queue.pop()()
    scope = card(detail(client, key), "coverage")
    assert scope["recovery"]["fallback"] == 1
    result = client.post(
        f"/api/jobs/{key}/matrix/recovery",
        json=dict(action="ack", revision=scope["revision"], items=scope["items"], basis="已核对场次原文"),
    )
    assert result.is_success, result.text
    checked = result.json()
    assert checked["recovery"]["verified"] == 1
    assert detail(client, key)["status"] == "coverage"
    monkeypatch.setattr(chat.workers, "submit", lambda fn, *args: fn(*args))
    turn(
        client,
        job_id=key,
        card_action=dict(type="confirm_coverage", revision=checked["revision"], items=checked["items"]),
    )
    draft = card(detail(client, key))
    assert draft["self_review"]["status"] == "attention"
    body = dict(job_id=key, drafts=draft["items"])
    assert client.post(ACCEPT, json=body).status_code == 409
    assert client.post(f"/api/jobs/{key}/review-ack", json={}).json() == {"acknowledged": True}
    with SessionLocal() as db:
        assert not db.query(DraftReceipt).filter_by(job_id=key).count()
    if stale:
        change_source(key)
        assert client.post(ACCEPT, json=body).status_code == 409
    else:
        assert len(client.post(ACCEPT, json=body).json()["created"]) == 1
