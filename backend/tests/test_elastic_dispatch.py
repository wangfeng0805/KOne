"""Real scheduling transitions, with model reads held at a controllable boundary."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from test_core import client
from test_delegate import queue, URL
from test_fair_dispatch import ADMIN, account, limits, submit
from app.ai_platform import dispatch, workforce
from app.api import chat
from app.db import SessionLocal
from app.models import GenerationJob
from app.services import jobs

WORKERS = "/api/platform/workers"


def view(client, auth):
    return client.get("/api/platform/work-report", headers=auth).json()["delegated"]


def status(client):
    return client.get(ADMIN).json()


def test_default_loan_drain_on_contention_and_reuse(client, queue, limits):
    a,b = account(),account()
    before = view(client,a)
    assert before["capacity"]["burst_limit"] == 10 and before["capacity"]["borrowing_enabled"]
    assert len(before["workers"]) == 5 and not any(w["temporary"] for w in before["workers"])
    first = [submit(client,a) for _ in range(15)]
    solo = view(client,a)
    assert len(queue) == len(solo["running"]) == 10 and len(solo["queued"]) == 5
    assert len({r["worker_id"] for r in solo["running"]}) == 10
    temporary = [w for w in solo["workers"] if w["temporary"]]
    assert [w["name"] for w in temporary] == [f"小卡 {n:02}" for n in range(6,11)]
    assert solo["capacity"]["borrowed"] == 5 and not solo["capacity"]["reclaiming"]
    assert len([r for r in solo["running"] if r["borrowed"] and r["temporary"]]) == 5
    assert status(client)["summary"]["utilization"] == 100
    second = [submit(client,b) for _ in range(2)]
    assert view(client,a)["capacity"]["reclaiming"] == 2
    assert len(view(client,b)["workers"]) == 5
    second.extend(submit(client,b) for _ in range(6))
    assert status(client)["summary"]["reclaiming"] == 5
    assert {j["id"] for j in view(client,a)["running"]} == set(first[:10])
    # The first returns may be permanent employees. Never interrupt a borrowed turn.
    for i in range(5):
        queue.pop(0)()
        assert len(queue)==10
        assert {j["id"] for j in view(client,b)["running"]} == set(second[:i+1])
        summary = status(client)["summary"]
        assert summary["borrowed"] == summary["reclaiming"] == 4-i
    assert status(client)["summary"]["temporary_running"] == 5
    # Drain all B work. Idle global slots automatically become available to A.
    for _ in range(8):
        queue.pop(5)()
    assert len(view(client,a)["running"]) == 10
    assert not view(client,b)["running"]
    while queue:
        queue.pop()()
    final = view(client,a)
    assert len(final["workers"]) == 10 and final["capacity"]["running"] == 0
    assert all(not w["running"] for w in final["workers"])
    assert sum(w["assigned"] for w in final["workers"]) == 15
    assert status(client)["summary"]["borrowed"] == status(client)["summary"]["reclaiming"] == 0
    events = [e for e in status(client)["events"] if e["job_id"] in first]
    assert Counter(e["action"] for e in events) == {"borrow":10,"return":10}
    for _ in range(6):
        submit(client,a)
    assert len(view(client,a)["workers"]) == 10
    assert sum(t["temporary"] for t in view(client,a)["running"]) == 1


def test_resize_switch_and_reactivate_without_new_submission(client, queue, limits):
    a=account()
    limits(borrowing_enabled=False)
    for _ in range(12):
        submit(client,a)
    assert len(queue)==5 and len(view(client,a)["workers"])==5
    limits(borrowing_enabled=True, burst_limit=8)
    assert len(queue)==8 and view(client,a)["capacity"]["borrowed"] == 3
    limits(burst_limit=6)
    assert len(queue)==8 and view(client,a)["capacity"]["reclaiming"]==2
    queue.pop()()
    assert len(queue)==7
    limits(borrowing_enabled=False)
    assert view(client,a)["capacity"]["reclaiming"]==2
    queue.pop()()
    queue.pop()()
    assert len(queue)==5
    queue.pop()()
    assert len(queue)==5
    limits(borrowing_enabled=True, burst_limit=10)
    assert len(queue)==8 and len(view(client,a)["workers"])==8


def test_temporary_employee_history_and_continuation(client, queue, limits):
    a=account()
    for _ in range(6):
        submit(client,a)
    temp, = [w for w in view(client,a)["workers"] if w["temporary"]]
    jid = temp["running"][0]["id"]
    wid = temp["id"]
    assert client.post(URL,headers=a,json=dict(url="4482",request_id=uuid4().hex,worker_id=wid)).status_code==422
    assert client.patch(WORKERS+"/"+wid,headers=a,json={"name":"不可改名"}).status_code in (409,422)
    queue.clear()
    with SessionLocal() as db:
        chat.recover_interrupted(db)
    assert not status(client)["tasks"]
    assert any(e["action"]=="recover" and e["job_id"]==jid for e in status(client)["events"])
    other = view(client,a)["workers"][0]
    body = dict(worker_id=wid, expected_worker_id=other["id"])
    assert client.put("/api/jobs/"+other["tasks"][0]["id"]+"/worker",headers=a,json=body).status_code==422
    limits(borrowing_enabled=False)
    assert client.post(URL+"/"+jid+"/retry",headers=a).status_code==202
    run, = view(client,a)["running"]
    assert run["worker_id"] == wid and run["temporary"] and not run["borrowed"]
    assert len(queue)==1
    queue.pop()()
    after = view(client,a)
    assert next(w for w in after["workers"] if w["id"]==wid)["assigned"]==1
    assert not after["running"] and after["capacity"]["borrowed"]==0
    assert client.put("/api/jobs/"+jid+"/worker",headers=a,
                      json=dict(worker_id=other["id"], expected_worker_id=wid)).is_success


def test_pinned_busy_does_not_reclaim_and_concurrent_admission(client, queue, limits):
    a,b = account(),account()
    wid=view(client,b)["workers"][0]["id"]
    def pin():
        res=client.post(URL,headers=b,json=dict(url="4482",request_id=uuid4().hex,worker_id=wid))
        assert res.status_code==202
    pin()
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(lambda _:submit(client,a), range(12)))
    pin()
    assert len(queue)==10
    team=view(client,a)
    assert len(team["workers"])==9 and len(set(w["id"] for w in team["workers"]))==9
    assert team["capacity"]["reclaiming"]==0
    assert len(view(client,b)["queued"])==1


def test_role_specific_elastic_identities_share_the_account_limit(client, queue, limits, monkeypatch):
    role="product"
    monkeypatch.setitem(workforce.DEFAULTS,role,("产品助手",1))
    def finish(ticket,events):
        with SessionLocal() as db:
            db.get(GenerationJob,ticket.job_id).status = "completed"
            db.commit()
    monkeypatch.setitem(dispatch._handlers,role,finish)
    limits(user_limit=1,burst_limit=3)
    with SessionLocal() as db:
        owner = "elastic-" + uuid4().hex[:8]
        for n in range(4):
            job=jobs.create(db,owner,f"产品{n}","analysis",[])
            job.state["delegation"]={"employee":role}
            dispatch.enqueue(db,job)
        db.commit()
    dispatch.pump()
    assert len(queue)==3
    assert {t["worker_name"] for t in status(client)["tasks"] if t["temporary"]} == {"产品助手 02","产品助手 03"}
    assert status(client)["summary"]["borrowed"]==2


def test_adjust_resident_count_keeps_custom_and_active_workers(client, queue, limits):
    a=account()
    original=view(client,a)["workers"]
    custom=client.post(WORKERS,headers=a,json={"name":"票务专员"}).json()
    limits(resident_count=3, borrowing_enabled=False)
    def roster():
        return client.get(WORKERS,headers=a).json()["workers"]
    reduced=roster()
    assert [w["name"] for w in reduced if not w["temporary"]]==["小卡 01","小卡 02","小卡 03","票务专员"]
    assert [w["id"] for w in reduced if w["temporary"]]==[w["id"] for w in original[3:]]
    for _ in range(6):
        submit(client,a)
    assert len(queue)==4
    limits(resident_count=7)
    assert len(queue)==5
    expanded=roster()
    assert len(expanded)==8 and not any(w["temporary"] for w in expanded)
    assert [r['id'] for r in expanded[:5]]==[r['id'] for r in original]
    # Busy employees retain their identity until the reservation is released.
    limits(resident_count=1)
    assert len(queue)==5
    assert sum(not w["temporary"] for w in roster())==5
    while queue:
        queue.pop()()
    assert {w['id'] for w in roster() if not w["temporary"]}=={custom["id"], original[0]["id"]}
    assert sum(w['assigned'] for w in view(client,a)['workers'])==6
    assert len(view(client,account())["workers"])==1


def test_promote_after_loan_preserves_pairing_and_colliding_custom_name(client, queue, limits):
    a=account()
    workers=view(client,a)["workers"]
    assert client.patch(WORKERS+'/'+workers[0]["id"],headers=a,json={"name":"小卡 06"}).is_success
    for _ in range(6):
        submit(client,a)
    temp, = [w for w in view(client,a)["workers"] if w["temporary"]]
    assert temp["name"]=="小卡 07"
    jid=temp["running"][0]["id"]
    limits(resident_count=6)
    assert next(w for w in view(client,a)["workers"] if w["id"]==temp["id"])["temporary"]
    queue.pop()()
    assert not next(w for w in view(client,a)["workers"] if w["id"]==temp["id"])["temporary"]
    assert [e["action"] for e in status(client)["events"] if e["job_id"]==jid]==["return","borrow"]
