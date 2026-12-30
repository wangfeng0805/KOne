"""Real worker / API, local temporary database and a controlled chat model."""
import json
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace

from app.ai_platform.records import Run
from app.api import chat
from app.db import SessionLocal
from app.models import GenerationJob
from app.services import coverage, jobs
from test_core import client
from test_jobs import story_turn, turn


def seed(client, monkeypatch, create=None):
    jid, _ = story_turn(client, message="。".join(f"核验出票记录序号{i}" for i in range(75)))
    if create:
        fake = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        monkeypatch.setattr(coverage.llm, "chat_client", lambda: fake)
    _, cards = turn(client, job_id=jid, card_action={"type":"confirm_generation"})
    assert cards[0]["cursor"] == 1 and cards[0]["total_parts"] == 4
    return f"/api/jobs/{jid}/matrix/analysis", cards[0]


def payload(card):
    return {"items":card["items"], "revision":card["revision"]}


def wait_for(client, url, status):
    until = monotonic() + 8
    while monotonic() < until:
        response = client.get(url)
        assert response.is_success, response.text
        data = response.json()
        if data["analysis"]["status"] == status:
            return data
        sleep(.03)
    raise AssertionError((data["analysis"], data["cursor"]))


def response(kwargs, usage=True):
    source = json.loads(kwargs["messages"][-1]["content"])["sources"][0]
    quote = source["text"].split("。")[0]
    result = {"points":[dict(source_id=source["id"], quote=quote, point=quote)]}
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(result)))],
        usage=SimpleNamespace(prompt_tokens=25, completion_tokens=7) if usage else None)


def test_pause_mid_call_and_resume_once(client, monkeypatch):
    started, release = Event(), Event()
    calls = []

    def model(**kw):
        calls.append(kw["messages"][-1]["content"])
        if len(calls)==2:
            started.set()
            assert release.wait(8)
        return response(kw, usage=len(calls)!=3)

    url, card = seed(client, monkeypatch, model)
    assert card["analysis"]["calls"] == 1
    card["items"][0].update(exclusion="保留排除原因",selected=False)
    try:
        first = client.post(url,json=payload(card))
        assert first.status_code == 202, first.text
        assert started.wait(4)
        progress = client.get(url).json()
        assert "items" not in progress and progress["cursor"] == 1
        active = progress["batch_current"]
        assert any(e["kind"]=="model" and e["status"]=="running" for e in active)
        assert "资料分段" in str(active) and "出票记录序号" not in str(active)
        run = {"run_id":progress["analysis"]["run_id"]}
        assert client.post(url,json=payload(card)).status_code == 409
        assert client.post(url.removesuffix("/analysis"),json=payload(card)).status_code == 409
        assert client.post("/api/chat/stream",json=dict(job_id=card["job_id"],card_action={
            "type":"confirm_coverage", **payload(card), "skipped_reason":"跳过"})).status_code == 409
        assert client.post(url+"/pause",json=run).json()["analysis"]["status"] == "pausing"
        reopened = client.get("/api/jobs/"+card["job_id"]).json()
        assert reopened["messages"][-1]["cards"][0]["analysis"]["status"] == "pausing"
    finally:
        release.set()
    paused = wait_for(client,url,"paused")
    assert len(calls)==paused["cursor"]==2
    assert paused["analysis"]["input_tokens"]==50
    assert paused["batch_process"][-1]["status"]=="ok"
    assert "汇入覆盖矩阵" in str(paused["batch_process"])
    assert client.post(url,json=payload(card)).status_code==409
    assert client.post(url,json=payload(paused)).status_code==202
    assert client.post(url+"/pause",json=run).status_code==409
    done = wait_for(client,url,"completed")
    # The timeline also includes optional vector searches, which do not count as extraction.
    attempts = [e for e in done["batch_process"] if e["kind"]=="model" and e["label"]=="测试点提取"]
    assert len({e["id"] for e in attempts}) == len(attempts) == 3
    stats = done["analysis"]
    assert done["cursor"]==stats["batches"]==stats["calls"]==len(set(calls))==len(calls)==4
    assert (stats["input_tokens"],stats["output_tokens"],stats["unknown_usage"])==(75,21,1)
    assert not done["items"][0]["selected"] and done["items"][0]["exclusion"]=="保留排除原因"
    assert client.post(url,json=payload(done)).status_code==409
    assert client.get("/api/jobs/"+card["job_id"]).json()["status"]=="coverage"
    with SessionLocal() as db:
        assert db.query(Run).filter_by(trace=card["job_id"],task="coverage").count()==4


def test_auto_failure_does_not_consume_segment(client,monkeypatch):
    attempts=[]
    def model(**kw):
        attempts.append(kw["messages"][-1]["content"])
        if len(attempts)==2:
            raise RuntimeError("private model error")
        return response(kw)
    url, card = seed(client,monkeypatch,model)
    assert client.post(url,json=payload(card)).status_code==202
    stopped = wait_for(client,url,"failed")
    assert stopped["cursor"]==1 and stopped["analysis"]["calls"]==2
    assert stopped["batch_process"][-1]["status"]=="error"
    assert stopped["analysis"]["unknown_usage"]==1 and "private" not in str(stopped)
    assert client.post(url,json=payload(stopped)).status_code==202
    done = wait_for(client,url,"completed")
    assert done["analysis"]["calls"]==5 and done["analysis"]["batches"]==4
    assert attempts[1]==attempts[2]


def test_recover_legacy_and_stale_worker(client,monkeypatch):
    url, card = seed(client,monkeypatch)
    with SessionLocal() as db:
        job=db.get(GenerationJob,card["job_id"])
        jobs.card_of(job,"coverage").pop("analysis",None)
        jobs.save(job)
        db.add(Run(actor=job.owner,trace=job.id,agent="kasiqa",task="coverage",prompt="old",
                   model="fixture",status="ok",elapsed_ms=5,input_tokens=10,output_tokens=3,citations=[]))
        db.commit()
    queue=[]
    with monkeypatch.context() as patch:
        patch.setattr(chat.workers,"submit",lambda func,*args:queue.append((func,args)))
        assert client.post(url,json=payload(card)).status_code==202
        with SessionLocal() as db:
            chat.recover_interrupted(db)
        paused=wait_for(client,url,"paused")
        assert paused["cursor"]==1 and paused["analysis"]["partial_history"]
        assert paused["analysis"]["calls"]==1 and paused["analysis"]["input_tokens"]==10
        assert client.post(url,json=payload(paused)).status_code==202
        worker, args = queue.pop(0)
        worker(*args)
        assert client.get(url).json()["cursor"]==1
    worker,args=queue.pop()
    worker(*args)
    done=wait_for(client,url,"completed")
    assert done["analysis"]["calls"]==1 and len(done["items"])==75


def test_start_and_review_cannot_overwrite_each_other(client, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from app.services import matrix
    url, card = seed(client, monkeypatch)
    entered, release = Event(), Event()
    check = matrix.review

    def slow_review(*args,**kwargs):
        if not kwargs.get("changed_only"):
            entered.set()
            assert release.wait(6)
        return check(*args, **kwargs)

    monkeypatch.setattr(matrix,"review",slow_review)
    with ThreadPoolExecutor(1) as pool:
        result = pool.submit(client.post,url.removesuffix("/analysis"),json=payload(card))
        try:
            assert entered.wait(3)
            assert client.post(url,json=payload(card)).status_code==409
        finally:
            release.set()
        assert result.result().is_success
    current=client.get(url).json()
    assert current["revision"]==card["revision"]+1 and current["cursor"]==1


def test_queued_pause_uses_no_model_and_respects_owner(client, monkeypatch):
    url, card = seed(client,monkeypatch)
    with SessionLocal() as db:
        job = db.get(GenerationJob,card["job_id"])
        job.state["delegation"] = dict(employee="kasiqa",sources=[],reason="资料分段尚未分析完")
        jobs.save(job)
        db.commit()
    queue=[]
    with monkeypatch.context() as patch:
        patch.setattr(chat.workers,"submit",lambda func,*args:queue.append((func,args)))
        active=client.post(url,json=payload(card)).json()
        run={"run_id":active["analysis"]["run_id"]}
        with SessionLocal() as db:
            from fastapi import HTTPException
            import pytest
            from app.services import matrix_batches
            with pytest.raises(HTTPException) as denial:
                matrix_batches.progress(db,"other-user",card["job_id"])
            assert denial.value.status_code==404
        assert client.post(url+"/pause",json=run).is_success
        worker, args=queue.pop()
        worker(*args)
    paused=wait_for(client,url,"paused")
    assert paused["cursor"]==1 and paused["analysis"]["calls"]==0
    assert client.post(url,json=payload(paused)).status_code==202
    done=wait_for(client,url,"completed")
    assert done["analysis"]["batches"]==4 and done["analysis"]["calls"]==0
    assert "已分析完成" in client.get("/api/jobs/"+card["job_id"]).json()["delegation"]["reason"]


def test_segment_preview(client, monkeypatch):
    url, card = seed(client, monkeypatch)
    base = url.removesuffix("analysis") + "parts/"
    preview = client.get(base + "1", params={"revision": card["revision"]})
    assert preview.status_code == 200
    assert "核验出票记录序号24" in preview.json()["text"]
    assert "核验出票记录序号23" not in preview.json()["text"]
    assert "no-store" in preview.headers["cache-control"]
    assert client.get(base + "-1?revision=1").status_code == 404
    assert client.get(base + "1?revision=999").status_code == 409
