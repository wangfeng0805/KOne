"""AC05/06. Exercise the real job, worker and review routes with local model doubles."""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from types import SimpleNamespace

import pytest

from app.db import SessionLocal
from app.models import Attachment, GenerationJob
from app.services import coverage, jobs
from test_core import client
from test_delegate import queue
from test_jobs import story_turn, turn
from test_matrix_batches import seed, payload, wait_for, response


def model_result(kind, kw):
    if kind == "model_error":
        raise RuntimeError("secret-provider-message")
    if kind == "valid":
        return response(kw)
    points = [] if kind == "empty" else [dict(source_id=99999, quote="不存在的原文", point="伪造")]
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(dict(points=points))))]
    )


def recover(client, card, **kwargs):
    return client.post(f"/api/jobs/{card['job_id']}/matrix/recovery", json={**payload(card), **kwargs})


def submit(client, card, **kwargs):
    return client.post(
        "/api/chat/stream",
        json=dict(job_id=card["job_id"], card_action={"type": "confirm_coverage", **payload(card), **kwargs}),
    )


@pytest.mark.parametrize(
    "kind,reason", [("no_model", "模型"), ("empty", "空"), ("filtered", "过滤"), ("model_error", "异常")]
)
@pytest.mark.parametrize("continuation", [False, True])
def test_distinct_reasons_survive_reload(client, monkeypatch, kind, reason, continuation):
    calls = []

    def create(**kw):
        calls.append(1)
        return model_result("valid" if continuation and len(calls) == 1 else kind, kw)

    if not continuation and kind == "no_model":
        monkeypatch.setattr(coverage.llm, "chat_client", lambda: None)
    url, card = seed(client, monkeypatch, None if not continuation and kind == "no_model" else create)
    idx = int(continuation)
    if continuation:
        if kind == "no_model":
            monkeypatch.setattr(coverage.llm, "chat_client", lambda: None)
        assert client.post(url, json=payload(card)).status_code == 202
        card = wait_for(client, url, "failed" if kind == "model_error" else "completed")
    failed = continuation and kind == "model_error"
    assert card["cursor"] == (1 if failed or not continuation else 4)
    saved = client.get(url).json()
    part = saved["parts"][idx]
    assert part["outcome"] == ("failed" if failed else "rule_fallback")
    assert reason in part["reason"] and "secret-provider-message" not in str(saved)
    assert idx in saved["recovery"]["retryable"]
    assert saved["recovery"]["unprocessed"] == 4 - saved["cursor"]
    assert saved["recovery"]["model"] == idx
    assert submit(client, saved, skipped_reason="忽略").status_code == 409
    if failed:
        assert recover(client, saved, action="ack", basis="已核对").status_code == 409


def small_card(client, monkeypatch):
    monkeypatch.setattr(coverage.llm, "chat_client", lambda: None)
    jid, _ = story_turn(client, message="允许上传图片")
    return turn(client, job_id=jid, card_action={"type": "confirm_generation"})[1][0]


def test_manual_review_requires_saved_items_and_current_source(client, monkeypatch):
    card = small_card(client, monkeypatch)
    assert submit(client, card).status_code == 409
    assert recover(client, card, action="ack", basis="  ").status_code == 422
    assert recover(client, card, action="ack", basis="文" * 501).status_code == 422
    ack = recover(client, card, action="ack", basis="核对原文允许上传图片")
    assert ack.status_code == 200, ack.text
    checked = ack.json()
    assert checked["recovery"]["verified"] == 1 and not checked["recovery"]["reason"]
    assert recover(client, card, action="ack", basis="重复").status_code == 409
    assert client.get("/api/jobs/" + card["job_id"]).json()["status"] == "coverage"
    with SessionLocal() as db:
        job = db.get(GenerationJob, card["job_id"])
        assert "核对原文允许上传图片" in str(job.state)
        db.get(Attachment, card["attachment_ids"][0]).extracted_text = "禁止上传图片"
        db.commit()
    assert submit(client, checked).status_code == 409
    stale = client.get(f"/api/jobs/{card['job_id']}/matrix/analysis").json()
    assert stale["recovery"]["stale"]
    assert recover(client, stale, action="ack", basis="旧证据").status_code == 409


def test_retry_targets_affected_segment_only(client, monkeypatch):
    calls = []

    def model(**kw):
        calls.append(json.loads(kw["messages"][-1]["content"])["sources"])
        return model_result("empty" if len(calls) == 1 else "valid", kw)

    url, card = seed(client, monkeypatch, model)
    assert client.post(url, json=payload(card)).status_code == 202
    full = wait_for(client, url, "completed")
    assert full["recovery"]["retryable"] == [0]
    assert recover(client, full, action="retry", part_index=1).status_code == 409
    assert recover(client, full, action="retry", part_index=0).status_code == 202
    done = wait_for(client, url, "completed")
    assert done["cursor"] == 4 and len(calls) == 5 and len(calls[-1]) == 1
    assert calls[0][0]["text"] == calls[-1][0]["text"]
    assert done["recovery"]["model"] == 4 and not done["recovery"]["reason"]
    assert done["items"][-3:] == full["items"][-3:]
    assert recover(client, full, action="ack", basis="旧核对").status_code == 409


def test_retry_failure_keeps_legacy_block_and_attempt_history(client, monkeypatch):
    card = small_card(client, monkeypatch)
    with SessionLocal() as db:
        job = db.get(GenerationJob, card["job_id"])
        saved = jobs.card_of(job, "coverage")
        saved.pop("_source_version")
        saved.pop("_needs_scope")
        for part in saved["parts"]:
            for key in ("_attempts", "outcome", "reason"):
                part.pop(key)
        jobs.save(job)
        db.commit()
    url = f"/api/jobs/{card['job_id']}/matrix/analysis"
    old = client.get(url).json()
    assert old["parts"][0]["outcome"] == "unknown"
    fake = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: model_result("model_error", kw)))
    )
    monkeypatch.setattr(coverage.llm, "chat_client", lambda: fake)
    assert recover(client, old, action="retry", part_index=0).status_code == 202
    failed = wait_for(client, url, "failed")
    assert failed["recovery"]["pending"] == [0] and failed["recovery"]["reason"]
    assert failed["items"] == old["items"]
    assert submit(client, failed).status_code == 409
    assert recover(client, failed, action="ack", basis="已对照原文").status_code == 200
    with SessionLocal() as db:
        job = db.get(GenerationJob, card["job_id"])
        saved = jobs.card_of(job, "coverage")
        assert saved["parts"][0]["_attempts"][-1]["outcome"] == "failed"
        assert saved["_checks"][-1]["reviewer"] == job.owner
        assert saved["_checks"][-1]["indices"] == [0]


def test_retry_then_manual_more_uses_next_segment(client, monkeypatch):
    calls = []

    def model(**kw):
        calls.append(json.loads(kw["messages"][-1]["content"])["sources"][0]["text"])
        return model_result("empty" if len(calls) == 1 else "valid", kw)

    url, card = seed(client, monkeypatch, model)
    assert recover(client, card, action="retry", part_index=0).status_code == 202
    paused = wait_for(client, url, "paused")
    assert paused["cursor"] == 1
    more = client.post(url.removesuffix("/analysis"), json=dict(**payload(paused), more=True))
    assert more.status_code == 200, more.text
    assert more.json()["cursor"] == 2 and calls[0] == calls[1] != calls[2]


def test_check_cannot_be_forged_or_reused_for_changed_selection(client, monkeypatch):
    card = small_card(client, monkeypatch)
    first = card["items"][0]
    first.update(rule_fallback=False, outcome="human_verified")
    assert submit(client, card).status_code == 409
    assert recover(client, card, action="ack", basis="已确认", reviewer="root").status_code == 422
    for invalid in ({}, dict(id=123), dict(id="T01", point=123)):
        bad = recover(client, dict(card, items=[invalid]), action="ack", basis="无效")
        assert bad.status_code in (409, 422)
    first["selected"] = False
    assert recover(client, card, action="ack", basis="未保存").status_code == 409
    first["selected"] = True
    ack = recover(client, card, action="ack", basis="已核对")
    assert ack.status_code == 200, ack.text
    checked = ack.json()
    assert checked["items"][0]["rule_fallback"]
    checked["items"][0]["gap"] = "事后调整"
    assert submit(client, checked).status_code == 409


def test_retry_does_not_restore_an_excluded_choice(client, monkeypatch):
    calls = []

    def model(**kw):
        calls.append(1)
        return model_result("empty" if len(calls) == 1 else "valid", kw)

    url, card = seed(client, monkeypatch, model)
    card["items"][0].update(selected=False, exclusion="原文已核对，本轮不测")
    saved = client.post(url.removesuffix("/analysis"), json=payload(card)).json()
    assert recover(client, saved, action="retry", part_index=0).status_code == 202
    paused = wait_for(client, url, "paused")
    same = [r for r in paused["items"] if r["point"] == saved["items"][0]["point"]]
    assert len(same) == 1 and not same[0]["selected"] and same[0]["exclusion"] == "原文已核对，本轮不测"


def test_delegated_original_changes_during_generation_no_self_review(client, queue, monkeypatch):
    from app.agent import loop
    from app.services import self_review
    from test_delegate import assign, detail

    previous = loop.run_chat
    calls = []

    def generate(db, *a, **kw):
        yield from previous(db, *a, **kw)
        if kw["card_action"]["type"] == "confirm_generation":
            original = db.get(Attachment, kw["attachment_ids"][0])
            original.extracted_text = original.extracted_text.replace("展示可用场次", "展示全部场次", 1)
            db.commit()

    monkeypatch.setattr(loop, "run_chat", generate)
    monkeypatch.setattr(self_review, "_ask", lambda *args: calls.append("asked"))
    key = assign(client)
    queue.pop()()
    result = detail(client, key)
    assert not calls and result["status"] == "coverage"
    assert "变化" in result["delegation"]["reason"]
    assert not any(c["type"] == "case_drafts" for m in result["messages"] for c in m["cards"])


def test_delegated_no_checklist_requires_scope_then_only_one_submission(client, queue, monkeypatch):
    from app.api import chat
    from app.services.zentao import ZentaoClient
    from test_delegate import assign, detail

    monkeypatch.setattr(
        ZentaoClient,
        "get_story",
        lambda self, sid, eid: self._story_out(
            dict(id=sid, title="查看场次", spec="展示可用场次"), "场次管理", "", []
        ),
    )
    key = assign(client)
    queue.pop()()
    result = detail(client, key)
    assert result["status"] == "coverage" and "必测范围待核对" in result["delegation"]["reason"]
    card = next(c for m in result["messages"] for c in m["cards"] if c["type"] == "coverage")
    assert card["recovery"]["scope_pending"] and card["recovery"]["model"] == 1
    assert submit(client, card).status_code == 409
    checked = recover(client, card, action="ack", basis="已确认仅核对可用场次").json()
    assert checked["recovery"]["scope_verified"] and not checked["recovery"]["reason"]
    monkeypatch.setattr(chat.workers, "submit", lambda fn, *a: fn(*a))
    assert submit(client, checked).status_code == 200
    assert detail(client, key)["status"] == "drafts"
    assert submit(client, checked).status_code == 409


def test_concurrent_ack(client, monkeypatch):
    card = small_card(client, monkeypatch)
    barrier = Barrier(2)

    def post(n):
        barrier.wait(timeout=7)
        return recover(client, card, action="ack", basis=f"确认原文 {n}").status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(post, [1, 2])) == [200, 409]
    with SessionLocal() as db:
        saved = jobs.card_of(db.get(GenerationJob, card["job_id"]), "coverage")
        assert len(saved["_checks"]) == 1 and saved["revision"] == card["revision"] + 1


def test_source_changed_while_retry_running(client, monkeypatch):
    started, release = Event(), Event()

    def create(**kw):
        started.set()
        assert release.wait(10)
        return response(kw)

    fake = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(coverage.llm, "chat_client", lambda: None)
    url, card = seed(client, monkeypatch)
    monkeypatch.setattr(coverage.llm, "chat_client", lambda: fake)
    try:
        assert recover(client, card, action="retry", part_index=0).status_code == 202
        assert started.wait(6)
        assert recover(client, card, action="ack", basis="重试中").status_code == 409
        with SessionLocal() as db:
            att = db.get(Attachment, card["attachment_ids"][0])
            att.extracted_text = att.extracted_text.replace("出票", "退票", 1)
            db.commit()
    finally:
        release.set()
    stopped = wait_for(client, url, "failed")
    assert stopped["items"] == card["items"] and stopped["cursor"] == 1
    assert stopped["recovery"]["stale"] and not stopped["recovery"]["retryable"]
    assert submit(client, stopped, skipped_reason="跳过").status_code == 409
