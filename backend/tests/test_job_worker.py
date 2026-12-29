"""Assign pending delegated work without restarting the job or moving completed work."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from uuid import uuid4

import pytest

from app.agent import loop
from app.ai_platform import dispatch
from app.ai_platform.records import Profile, WorkEvent
from app.ai_platform.workforce import Assignment, Worker
from app.db import SessionLocal
from app.models import GenerationJob, Operation, User
from app.services.auth import create_token
from app.services.zentao import ZentaoClient, ZentaoError
from test_core import add_tester, client
from test_delegate import URL, assign, detail, queue, report
from test_jobs import turn


ACTOR = "worker_change_owner"


@pytest.fixture(scope="module", autouse=True)
def isolated_account(client):
    # Keep synthetic queue and pending rows out of other suites' work reports.
    with SessionLocal() as db:
        user = User(username=ACTOR, password_hash="unused")
        add_tester(db, user)
        db.commit()
        client.headers["Authorization"] = "Bearer " + create_token(user)


def pending(status="decision", employee="kasiqa"):
    state = dict(messages=[dict(role="bot", text="私密问题", cards=[
        dict(type="decision_card", pending_ids=["q"], questions=[dict(id="q")])])])
    if employee:
        state["delegation"] = dict(employee=employee, reason="待澄清", sources=[], note="旧要求")
    jid = uuid4().hex
    with SessionLocal() as db:
        db.add(GenerationJob(id=jid, owner=ACTOR, title="测试委派", status=status, state=state))
        db.commit()
    return jid


def change(client, jid, worker, expected=None, **kwargs):
    return client.put(f"/api/jobs/{jid}/worker",
                      json=dict(worker_id=worker, expected_worker_id=expected), **kwargs)


def test_legacy_assignment_preserves_pending_card_and_is_idempotent(client, queue):
    jid = pending()
    worker = report(client)["workers"][0]
    with SessionLocal() as db:
        state = deepcopy(db.get(GenerationJob, jid).state)
    result = change(client, jid, worker["id"])
    assert result.status_code == 200, result.text
    assert result.json()["worker_id"] == worker["id"]
    assert result.json()["worker_name"] == worker["name"]
    assert change(client, jid, worker["id"], worker["id"]).status_code == 200
    state["delegation"]["worker_id"] = worker["id"]
    with SessionLocal() as db:
        job = db.get(GenerationJob, jid)
        assert job.status == "decision" and job.state == state
        first = db.get(Assignment, jid)
        assert (first.actor, first.role, first.worker_id) == (ACTOR, "kasiqa", worker["id"])
        event = db.query(Operation).filter_by(actor=ACTOR, target=jid).one()
        assert worker["name"] in event.detail and "私密问题" not in event.detail
        assert not db.query(dispatch.Ticket).filter_by(job_id=jid).count()
    row = next(t for t in report(client)["workers"][0]["tasks"] if t["id"] == jid)
    assert row["clarifications"] == 1 and row["reason"] == "待澄清"
    assert not queue


def test_missing_legacy_worker_can_be_replaced_as_shown_in_report(client):
    jid = pending()
    with SessionLocal() as db:
        job = db.get(GenerationJob, jid)
        job.state = dict(job.state, delegation=dict(job.state["delegation"], worker_id=uuid4().hex))
        db.commit()
    team = report(client)
    row = next(t for t in team["tasks"] if t["id"] == jid)
    assert row["worker_id"] is None
    worker = team["workers"][1]
    assert change(client, jid, worker["id"], row["worker_id"]).status_code == 200
    assert detail(client, jid)["worker_id"] == worker["id"]


def test_transfer_pins_retry_without_resubmitting_original_request(client, queue, monkeypatch):
    first, second = report(client)["workers"][:2]
    key = uuid4().hex
    jid = assign(client, request_id=key, worker_id=first["id"])
    with monkeypatch.context() as patch:
        def fail(*args):
            raise ZentaoError("fixture failure")
        patch.setattr(ZentaoClient, "get_story", fail)
        queue.pop()()
    with SessionLocal() as db:
        job = db.get(GenerationJob, jid)
        state = deepcopy(job.state)
    assert change(client, jid, second["id"], first["id"]).status_code == 200
    assert change(client, jid, first["id"], first["id"]).status_code == 409
    assert assign(client, request_id=key, worker_id=first["id"]) == jid
    assert not queue
    state["delegation"]["worker_id"] = second["id"]
    with SessionLocal() as db:
        job = db.get(GenerationJob, jid)
        assert job.status == "failed" and job.state == state
        assert db.get(Assignment, jid).worker_id == first["id"]
    after = report(client)
    assert jid not in {j["id"] for j in after["workers"][0]["tasks"]}
    assert jid in {j["id"] for j in after["workers"][1]["tasks"]}
    assert client.post(f"{URL}/{jid}/retry").status_code == 202
    with SessionLocal() as db:
        assert db.query(dispatch.Ticket).filter_by(job_id=jid).one().reserved == second["id"]
    queue.pop()()
    assert detail(client, jid)["worker_name"] == second["name"]


def test_answer_after_transfer_and_keep_historical_metrics(client, queue, monkeypatch):
    original = loop.run_chat

    def ask(*args, **kw):
        if kw["card_action"]["type"] == "analyze":
            yield dict(type="card", card=dict(type="decision_card", hierarchy={"product": "场次"}, meta={},
                       questions=[dict(id="q", question="包含失效场次吗？", options=["是", "否"])]))
        else:
            yield from original(*args, **kw)

    monkeypatch.setattr(loop, "run_chat", ask)
    first, second, third = report(client)["workers"][:3]
    jid = assign(client, worker_id=first["id"])
    queue.pop()()
    old = detail(client, jid)
    assert old["status"] == "decision"
    assert change(client, jid, second["id"], first["id"]).status_code == 200
    assert not queue and detail(client, jid)["messages"] == old["messages"]
    monkeypatch.setattr(dispatch.executor, "submit", lambda fn, *args: fn(*args))
    turn(client, job_id=jid, card_action=dict(type="confirm_generation",
         answers=[dict(id="q", question="包含失效场次吗？", answer="否")]))
    assert detail(client, jid)["status"] == "drafts"
    before = report(client)
    assert change(client, jid, third["id"], second["id"]).status_code == 200
    after = report(client)
    assert jid in {j["id"] for j in after["workers"][2]["tasks"]}
    for current, previous in zip(after["workers"], before["workers"]):
        for metric in ("assigned", "analyses", "generated", "reused"):
            assert current[metric] == previous[metric]
    with SessionLocal() as db:
        assert db.get(Assignment, jid).worker_id == first["id"]
        event = db.query(WorkEvent).filter_by(job_id=jid, kind="delegated.generated").one()
        assert event.worker_id == second["id"]


def test_parallel_changes_only_one_wins(client):
    jid = pending()
    workers = report(client)["workers"][:2]
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda w: change(client, jid, w["id"]), workers))
    assert sorted(r.status_code for r in responses) == [200, 409]
    winner = next(r.json()["worker_id"] for r in responses if r.status_code == 200)
    assert detail(client, jid)["worker_id"] == winner
    with SessionLocal() as db:
        assert db.get(Assignment, jid).worker_id == winner
        assert db.query(Operation).filter_by(target=jid).count() == 1


@pytest.mark.parametrize("status", ["queued", "reading", "analysis", "generating", "reviewing", "completed"])
def test_only_pending_jobs_can_move(client, status):
    assert change(client, pending(status), report(client)["workers"][0]["id"]).status_code == 409


def test_role_account_scope_and_required_precondition(client):
    worker = report(client)["workers"][0]["id"]
    jid = pending()
    with SessionLocal() as db:
        other = User(username="job_worker_other", password_hash="unused")
        add_tester(db, other)
        db.flush()
        headers = {"Authorization": "Bearer " + create_token(other)}
        foreign = Worker(actor=other.username, role="kasiqa", number=1, name="其他人")
        wrong_role = Worker(actor=ACTOR, role="product", number=1, name="产品")
        db.add_all([foreign, wrong_role])
        db.commit()
        assert change(client, jid, foreign.id, headers=headers).status_code == 404
        for wid in (foreign.id, wrong_role.id, uuid4().hex):
            assert change(client, jid, wid).status_code == 404
        db.merge(Profile(user_id=other.id, jobs=["PM"]))
        db.commit()
        assert change(client, jid, foreign.id, headers=headers).status_code == 403
    for employee in (None, "product"):
        assert change(client, pending(employee=employee), worker).status_code == 409
    for payload in (dict(worker_id=worker), dict(expected_worker_id=None),
                    dict(worker_id=worker, expected_worker_id=None, owner=ACTOR)):
        assert client.put(f"/api/jobs/{jid}/worker", json=payload).status_code == 422
    with SessionLocal() as db:
        assert not db.get(Assignment, jid)
        assert not db.get(GenerationJob, jid).state["delegation"].get("worker_id")
