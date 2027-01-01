"""Delegation, independent draft review and human acceptance on isolated fixtures."""
from uuid import uuid4

import pytest

from test_core import add_tester, client
from test_delegate import assign, detail, queue, report
from test_jobs import turn, story_fixture
from app.api import chat
from app.agent import loop
from app.db import SessionLocal
from app.models import DraftReceipt, Operation, User
from app.services import jobs, qa_model, self_review
from app.services.auth import create_token
from app.services.zentao import ZentaoClient


@pytest.fixture
def two_point_queue(queue, monkeypatch):
    monkeypatch.setattr(ZentaoClient, "get_story", lambda self, sid, eid: self._story_out(
        dict(id=sid, title="查看场次", spec="查询场次与场地", verify="展示可用场次。查看场地"),
        "场次管理", "", []))
    return queue


def card(data, kind="case_drafts"):
    return next(c for m in data["messages"] for c in m["cards"] if c["type"] == kind)


def pending(client, key):
    return next(t for t in report(client)["tasks"] if t["id"] == key)


def verdict(payload, warnings=()):
    return dict(results=[dict(draft_id=d["draft_id"], issues=list(warnings)) for d in payload["drafts"]], issues=[])


def test_review_is_private_until_finished_and_cannot_accept(client, queue, monkeypatch):
    key = assign(client)
    url = f"/api/jobs/{key}/review-ack"
    seen = []
    def review(task, payload):
        assert task == "review"
        data = detail(client, key)
        seen.append(data["status"])
        assert data["status"] == "reviewing"
        assert any(t["id"] == key and t["status"] == "reviewing" for t in report(client)["running"])
        assert not any(t["id"] == key for t in report(client)["tasks"])
        assert not any(c["type"] == "case_drafts" for m in data["messages"] for c in m["cards"])
        assert client.get(f"/api/jobs/{key}/deletion").status_code == 409
        assert client.post(url, json={}).status_code == 409
        assert client.post("/api/drafts/accept", json=dict(job_id=key,drafts=payload["drafts"])).status_code == 409
        return verdict(payload, ["请核对场次已过期时的处理方式"])
    monkeypatch.setattr(qa_model, "ask", review)
    queue.pop()()
    assert seen == ["reviewing"]
    result = card(detail(client, key))
    assert result["self_review"]["status"] == "attention"
    row = pending(client, key)
    assert row["reviews"] == 1 and row["self_review"]["issue_count"] >= 1 and row["reason"]
    draft = dict(result["items"][0], self_review={"acknowledged":True}, title="人工修改场次")
    body = dict(job_id=key, drafts=[draft])
    assert client.post("/api/drafts/accept", json=body).status_code == 409
    with SessionLocal() as db:
        user = User(username=uuid4().hex, password_hash="unused")
        add_tester(db, user)
        db.commit()
        headers = {"Authorization": "Bearer " + create_token(user)}
    assert client.post(url, json={}, headers=headers).status_code == 404
    for _ in range(2):
        assert client.post(url, json={}).json() == {"acknowledged":True}
    assert pending(client,key)["self_review"]["acknowledged"]
    assert card(detail(client,key))["self_review"]["acknowledged"]
    with SessionLocal() as db:
        assert db.query(Operation).filter_by(action="核对自检问题",target=key).count() == 1
        assert not db.query(DraftReceipt).filter_by(job_id=key).count()
    assert len(client.post("/api/drafts/accept", json=body).json()["created"]) == 1
    assert client.post("/api/drafts/accept", json=body).json()["created"] == []
    assert detail(client,key)["status"] == "completed"


def test_only_unresolved_answers_are_required(client, queue, monkeypatch):
    def model(task, payload):
        if task == "resolve":
            doc = next(s for s in payload["sources"] if "展示可用场次" in s["text"])
            return dict(decisions=[dict(id="first",answer="可用场次",source=doc["id"],quote="展示可用场次")])
        return verdict(payload)
    def ask(*args, **kw):
        if kw["card_action"]["type"] == "analyze":
            yield dict(type="card",card=dict(type="decision_card",hierarchy={"product":"场次管理"},meta={},
                questions=[dict(id="first",question="展示可用场次还是所有场次？",options=["可用场次","所有场次"]),
                           dict(id="next",question="是否覆盖预约？",options=["是","否"])]))
        else:
            # Cover the story and both confirmed answers in one case.
            yield dict(type="card", card=dict(type="case_drafts", items=[
                dict(title="核对预约", point_ids=["T01","T02","T03"],
                     steps=[dict(step="查看预约",expected="显示可用场次")])]))
    monkeypatch.setattr(qa_model, "ask", model)
    monkeypatch.setattr(loop,"run_chat",ask)
    key=assign(client)
    queue.pop()()
    decision=card(detail(client,key),"decision_card")
    assert decision["pending_ids"] == ["next"] and decision["_answers"] == {"first":"可用场次"}
    assert pending(client,key)["clarifications"] == 1
    for answers in ([], [dict(id="next",answer="")], [dict(id="next",answer="伪造")]):
        result = client.post("/api/chat/stream", json=dict(job_id=key,card_action=dict(type="confirm_generation",answers=answers)))
        assert result.status_code == 422
    monkeypatch.setattr(chat.workers,"submit",lambda fn,*args:fn(*args))
    turn(client,job_id=key,card_action=dict(type="confirm_generation",answers=[dict(id="next",answer="是")]))
    data=detail(client,key)
    assert card(data,"decision_card")["_answers"] == {"first":"可用场次","next":"是"}
    assert card(data)["self_review"]["status"]=="passed", card(data)["self_review"]
    assert data["status"]=="drafts" and pending(client,key)["reviews"]==1


def test_review_retry_preserves_drafts_counts_once(client,queue,monkeypatch):
    before=report(client)["generated"]
    key=assign(client)
    seen=[]
    def crash(db,job,points,drafts):
        seen.append(drafts[0]["draft_id"])
        raise RuntimeError("interrupted")
    with monkeypatch.context() as patch:
        patch.setattr(self_review,"review",crash)
        queue.pop()()
    assert detail(client,key)["status"]=="failed" and before==report(client)["generated"]
    monkeypatch.setattr(qa_model, "ask", lambda task, payload: None)
    monkeypatch.setattr(chat.workers,"submit",lambda fn,*args:fn(*args))
    turn(client,job_id=key,card_action=dict(type="retry"))
    result=card(detail(client,key))
    assert result["self_review"]["status"]=="unavailable"
    assert seen==[result["items"][0]["draft_id"]] and before+1==report(client)["generated"]
    assert pending(client,key)["reason"]
    with SessionLocal() as db:
        assert not db.query(DraftReceipt).filter_by(job_id=key).count()


def test_partial_generation_repairs_missing_once_and_reviews_all(client,two_point_queue,monkeypatch):
    calls=[]
    def one(*args,**kw):
        if kw["card_action"]["type"]=="confirm_generation":
            calls.append(len(calls)+1)
            pid=f"T0{calls[-1]}"
            yield dict(type="card",card=dict(type="case_drafts",items=[
                dict(title="检查"+pid,steps=[dict(step="查询"+pid,expected="显示"+pid)],point_ids=[pid])]))
    monkeypatch.setattr(loop,"run_chat",one)
    monkeypatch.setattr(qa_model,"ask",lambda task, payload:verdict(payload))
    key=assign(client)
    two_point_queue.pop()()
    assert calls==[1,2]
    result=card(detail(client,key))
    assert [d["point_ids"] for d in result["items"]]==[["T01"],["T02"]]
    assert result["self_review"]["checked"]==2


def test_personal_job_never_auto_submitted_or_reviewed(client,queue,monkeypatch):
    monkeypatch.setattr(qa_model,"ask",lambda *a: pytest.fail("自主判断仅限委派"))
    monkeypatch.setattr(chat.workers,"submit",lambda fn,*args:fn(*args))
    key=story_fixture()
    turn(client,job_id=key)
    assert detail(client,key)["status"]=="decision"
    turn(client,job_id=key,card_action=dict(type="confirm_generation"))
    coverage=card(detail(client,key),"coverage")
    turn(client,job_id=key,card_action=dict(type="confirm_coverage",items=coverage["items"]))
    assert "self_review" not in card(detail(client,key))
    assert client.post(f"/api/jobs/{key}/review-ack",json={}).status_code==409


def test_interrupted_private_review_is_resumable(client,queue,monkeypatch):
    from app.models import GenerationJob
    key = assign(client)
    def stop(db,job,points,drafts):
        raise RuntimeError("stop")
    with monkeypatch.context() as patch:
        patch.setattr(self_review,"review",stop)
        queue.pop()()
    with SessionLocal() as db:
        job=db.get(GenerationJob,key)
        assert len(job.state["generated"])==1
        job.status="reviewing"
        db.commit()
        chat.recover_interrupted(db)
    assert detail(client,key)["status"]=="failed"
    assert "自检中断" in pending(client,key)["reason"]
    monkeypatch.setattr(chat.workers,"submit",lambda fn,*args:fn(*args))
    monkeypatch.setattr(qa_model, "ask", lambda task, payload:verdict(payload))
    turn(client,job_id=key,card_action=dict(type="retry"))
    assert card(detail(client,key))["self_review"]["checked"]==1


def test_rule_change_during_review_reopens_scope(client,queue,monkeypatch):
    from app.services import matrix
    available = [dict(id="pin",text="展示可用场次",revision=1)]
    monkeypatch.setattr(matrix.enterprise,"retrieve",lambda *a,**kw:available)
    monkeypatch.setattr(matrix.enterprise,"resolve",lambda *a,**kw:available)
    def model(task,payload):
        if task=="resolve":
            return dict(decisions=[dict(id="T01",action="新增",source="rule:pin",quote="展示可用场次")])
        available.clear()
        return verdict(payload)
    monkeypatch.setattr(qa_model, "ask", model)
    before=report(client)["generated"]
    key=assign(client,sources=["knowledge"])
    queue.pop()()
    data=detail(client,key)
    assert not available
    assert data["status"]=="coverage" and "重新匹配" in pending(client,key)["reason"]
    assert not card(data,"coverage").get("_submitted") and card(data,"coverage")["revision"]>1
    assert not any(c["type"]=="case_drafts" for m in data["messages"] for c in m["cards"])
    assert report(client)["generated"]==before
    scope=card(data,"coverage")
    res=client.post(f"/api/jobs/{key}/matrix",json=dict(items=scope["items"],revision=scope["revision"]))
    assert res.status_code==200 and res.json()["items"][0]["evidence_ids"]==[]


def test_exact_generated_repeat_is_removed_without_combining_different_scenarios(client,queue,monkeypatch):
    def duplicate(*args,**kw):
        if kw["card_action"]["type"]=="confirm_generation":
            original=dict(title="核对开场",steps=[dict(step="查询开场",expected="显示可用场次")],point_ids=["T01"])
            yield dict(type="card",card=dict(type="case_drafts",items=[
                original, dict(original), dict(original, precondition="已有预约")]))
    monkeypatch.setattr(loop,"run_chat",duplicate)
    monkeypatch.setattr(qa_model,"ask",lambda task,payload:verdict(payload))
    key=assign(client)
    queue.pop()()
    result=card(detail(client,key))
    assert len(result["items"])==2
    assert result["self_review"]["duplicates_removed"]==1 and result["self_review"]["status"]=="passed"
    assert pending(client,key)["reviews"]==2


def test_long_assignment_runs_through_final_segment(client,queue,monkeypatch):
    monkeypatch.setattr(ZentaoClient,"get_story",lambda self,sid,eid:self._story_out(
        dict(id=sid,title="查看场次",spec="展示可用场次。"*255,verify="展示可用场次"),"场次管理","",[]))
    counter=[]
    def one(*args,**kw):
        if kw["card_action"]["type"]=="confirm_generation":
            start=len(counter)+1
            counter.extend(range(start,start+6))
            yield dict(type="card",card=dict(type="case_drafts",items=[
                dict(title=f"检查场次{start}",steps=[dict(step="查询",expected="显示场次")],
                     point_ids=[f"T{n:02}" for n in counter[-6:]])]))
    monkeypatch.setattr(loop,"run_chat",one)
    monkeypatch.setattr(qa_model,"ask",lambda task,payload:verdict(payload))
    key=assign(client)
    queue.pop()()
    data=detail(client,key)
    coverage=card(data,"coverage")
    assert coverage["cursor"]==coverage["total_parts"]>10
    assert data["status"]=="drafts"


def test_cloud_outage_saves_partial_and_skips_missing_pass(client,two_point_queue,monkeypatch):
    from app.ai_platform import gateway
    calls=[]
    def partial(*args,**kw):
        if kw["card_action"]["type"]=="confirm_generation":
            calls.append(1)
            yield dict(type="card",card=dict(type="case_drafts",items=[
                dict(title="检查",steps=[dict(step="查询",expected="显示")],point_ids=["T01"])]))
            raise gateway.CloudFailure(TimeoutError("private"),3)
    monkeypatch.setattr(loop,"run_chat",partial)
    key=assign(client)
    two_point_queue.pop()()
    item=detail(client,key)
    message=item["messages"][-1]["text"]
    assert calls==[1] and item["status"]=="failed"
    assert all(x in message for x in ("超时","1/2","T02","3 次")) and "private" not in message
    rows=client.get("/api/platform/runtime-logs",params={"kind":"business","q":key}).json()["items"]
    assert rows and "超时" in rows[0]["error"]


@pytest.mark.parametrize("skip", [True, False])
def test_partial_drafts_resumable(client, two_point_queue, monkeypatch, skip):
    calls = []
    def generate(*args, **kw):
        if kw["card_action"]["type"] == "confirm_generation":
            pid = "T01" if not calls else "T02"
            calls.append(pid)
            if len(calls) == 2:
                return
            yield dict(type="card", card=dict(type="case_drafts", items=[
                dict(title="检查"+pid, steps=[dict(step="查询"+pid, expected=kw["card_action"]["selected_scopes"][0])],
                     point_ids=[pid])]))
    monkeypatch.setattr(loop, "run_chat", generate)
    monkeypatch.setattr(qa_model, "ask", lambda task, payload: verdict(payload))
    key = assign(client)
    two_point_queue.pop()()
    data = detail(client, key)
    assert data["retryable"]
    first = card(data)
    assert first["recovery"] == {"missing":["T02"], "total":2}
    draft = first["items"][0]
    assert first["assertion_coverage"]["covered"] == 1
    accepted = client.post("/api/drafts/accept", json=dict(job_id=key, drafts=[draft]))
    assert accepted.is_success and accepted.json()["assertion_coverage"] == first["assertion_coverage"]
    replay = client.post("/api/drafts/accept", json=dict(job_id=key, drafts=[draft])).json()
    assert not replay["created"] and replay["accepted_ids"] == accepted.json()["accepted_ids"]
    assert detail(client, key)["retryable"]
    url = f"/api/jobs/{key}/skip-missing"
    if skip:
        assert client.post(url, json={"missing":["T01"]}).status_code == 409
        assert client.post(url, json={"missing":["T02"]}).is_success
        assert detail(client, key)["status"] == "completed"
        assert calls == ["T01", "T02"]
    else:
        monkeypatch.setattr(chat.workers, "submit", lambda fn,*args:fn(*args))
        turn(client, job_id=key, card_action=dict(type="retry"))
        assert len(card(detail(client,key))["items"]) == 2
    data = detail(client,key)
    assert not data["retryable"]
    assert card(data)["items"][0]["accepted_case_id"]
    assert client.post(url, json={"missing":["T02"]}).status_code == 409
