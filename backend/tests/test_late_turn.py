"""AC09. Delayed worker completions must never publish into another turn."""

from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from threading import Event

import pytest

from app.api import chat, delegation
from app.db import SessionLocal
from app.models import DraftReceipt, GenerationJob, TestCase as Case
from app.services import jobs
from test_core import client
from test_jobs import checked_coverage, story_fixture, story_turn, turn


def _running():
    key = story_fixture("整卡转赠")
    with SessionLocal() as db:
        job = jobs.load(db, "admin", key)
        job.status = "analysis"
        job.state.update(interrupt_id=111, stage="analyze", library_id=1, message="保留我的原话")
        jobs.save(job)
        db.commit()
    return key


def _replace(key, kind):
    # A restart/retry may leave the job in the same stage, or a faster worker
    # may already have committed later work under the very same ticket.
    with SessionLocal() as db:
        job = db.get(GenerationJob, key)
        if kind == "new_ticket":
            job.state["interrupt_id"] = 222
        elif kind == "new_status":
            job.status = "interrupted"
        elif kind == "new_stage":
            job.state["stage"] = "confirm_generation"
        elif kind == "new_progress":
            job.state["coverage_progress"] = dict(cursor=7, total_parts=9)
        elif kind == "new_scope":
            job.state["confirmed"] = dict(ignored_scopes=["短信通知"])
        jobs.save(job)
        db.commit()
        return job.status, job.state


@pytest.mark.parametrize("kind", ["new_ticket", "new_status", "new_stage", "new_progress", "new_scope"])
@pytest.mark.parametrize("result", ["success", "error", "checkpoint"])
def test_late_turn_cannot_replace_new_state(client, monkeypatch, kind, result):
    key = _running()
    saved = []

    def delayed(db, job, emit):
        saved.append(_replace(key, kind))
        if result == "error":
            raise RuntimeError("provider details")
        if result == "checkpoint":
            job.state["generated"] = [dict(draft_id="obsolete")]
            jobs.save(job)
            db.commit()
        return "decision", "已过期的旧回复", []

    monkeypatch.setattr(jobs, "_step", delayed)
    queue = Queue()
    chat.process(key, "admin", queue)
    assert saved
    with SessionLocal() as db:
        job = db.get(GenerationJob, key)
        assert (job.status, job.state) == saved[0]
    assert list(queue.queue) == [None]


def test_old_ticket_does_not_start_work_or_record_an_error(client, monkeypatch):
    key = _running()
    expected = _replace(key, "new_ticket")
    called = []
    monkeypatch.setattr(jobs, "execute", lambda *args: called.append(True))
    events = Queue()
    chat.process(key, "admin", events, ticket_id=111)
    assert not called and list(events.queue) == [None]
    with SessionLocal() as db:
        job = db.get(GenerationJob, key)
        assert (job.status, job.state) == expected


def test_late_read_failure_does_not_poison_next_attempt(client):
    key = _running()
    with SessionLocal() as db:
        db.get(GenerationJob, key).status = "reading"
        db.commit()
    expected = _replace(key, "new_ticket")
    delegation._fail_read(key, "admin", RuntimeError("offline"), 0, ticket_id=111)
    with SessionLocal() as db:
        job = db.get(GenerationJob, key)
        assert (job.status, job.state) == expected


def test_restart_in_second_batch_keeps_first_six_drafts_and_approval(client, monkeypatch):
    from app.agent import loop

    rules = [f"查看演出场次编号{i}" for i in range(7)]
    key, _ = story_turn(client, message="。".join(rules))
    _, cards = turn(client, job_id=key, card_action=dict(type="confirm_generation"))
    approval = checked_coverage(client, cards[0])
    calls = []
    saved = []

    def generate(*args, **kw):
        batch = kw["card_action"]["selected_scopes"]
        calls.append(batch)
        if len(calls) == 2:
            # Commit the actual startup recovery while the second reply is still in flight.
            with SessionLocal() as db:
                chat.recover_interrupted(db)
                snapshot = db.get(GenerationJob, key)
                saved.extend(snapshot.state["generated"])
                assert snapshot.status == "failed"
        result = [
            dict(
                title="过期回复" if len(calls) == 2 else rule,
                point_ids=[f"T{rules.index(rule) + 1:02d}"],
                steps=[dict(step="查询", expected=rule)],
            )
            for rule in batch
        ]
        yield dict(type="card", card=dict(type="case_drafts", items=result))

    monkeypatch.setattr(loop, "run_chat", generate)
    _, old = turn(client, job_id=key, card_action=approval)
    assert not old and len(saved) == 6
    with SessionLocal() as db:
        interrupted = db.get(GenerationJob, key)
        assert interrupted.status == "failed"
        assert interrupted.state["generated"] == saved
        checked = jobs.card_of(interrupted, "coverage")["_checks"]
    _, cards = turn(client, job_id=key, card_action=dict(type="retry"))
    drafts = next(c["items"] for c in cards if c["type"] == "case_drafts")
    assert calls == [rules[:6], rules[6:], rules[6:]]
    assert [d["title"] for d in drafts] == rules
    assert len({d["draft_id"] for d in drafts}) == 7
    assert [d["draft_id"] for d in drafts[:6]] == [d["draft_id"] for d in saved]
    with SessionLocal() as db:
        complete = db.get(GenerationJob, key)
        assert complete.status == "drafts"
        assert jobs.card_of(complete, "coverage")["_checks"] == checked


def test_racing_accepts_share_one_receipt(client, monkeypatch):
    from app.api import cases

    drafts = [dict(title="仅一条", steps=[dict(step="转赠", expected="成功")])]
    job_id = story_fixture(drafts=drafts)
    body = dict(job_id=job_id, drafts=drafts)
    first = Event()
    entered_again = Event()
    create = cases.case_svc.create_case

    def paused_create(*args, **kwargs):
        if first.is_set():
            entered_again.set()
        else:
            first.set()
            # A second request must wait for the durable receipt before reading.
            entered_again.wait(0.3)
        return create(*args, **kwargs)

    monkeypatch.setattr(cases.case_svc, "create_case", paused_create)
    with ThreadPoolExecutor(2) as pool:
        one = pool.submit(client.post, "/api/drafts/accept", json=body)
        assert first.wait(5)
        two = pool.submit(client.post, "/api/drafts/accept", json=body)
        results = [f.result(timeout=8) for f in (one, two)]
    assert all(r.status_code == 200 for r in results)
    assert sorted(len(r.json()["created"]) for r in results) == [0, 1]
    assert not entered_again.is_set()
    with SessionLocal() as db:
        case_id = db.query(DraftReceipt).filter_by(job_id=job_id).one().case_id
        assert all(r.json()["accepted_ids"] == [case_id] for r in results)
        assert db.query(Case).filter_by(title="仅一条").count() == 1
