"""V2.3 uses normal project rules, actual auth and an isolated per-test ledger."""
from datetime import date, datetime, time, timedelta

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import Session

from app.main import app
from app.models import User
from app.services.auth import create_token
from app.services.delivery import Project
from test_delivery_bugs import engine, project, tested_sr, FACTS

PATH = "/api/home/collaboration"


@pytest.fixture
def team(engine, project, tested_sr):
    ids, post, snapshot = project
    story, dev, qa, acceptance = tested_sr
    client = TestClient(app)
    with Session(engine) as db:
        users = {u.username: {"Authorization": "Bearer " + create_token(u)} for u in db.query(User)}
        pid = db.query(Project).one().id

    def call(who, endpoint="", code=200, **kwargs):
        headers = users[who] if who else {}
        if endpoint in ("", "/preview"):
            res = client.get(PATH + endpoint, params=kwargs, headers=headers)
        else:
            res = client.post(PATH + endpoint, json=kwargs, headers=headers)
        assert res.status_code == code, res.text
        return res.json()

    target = dict(project_id=pid, kind="stories", target_id=story["id"])
    yield call, target, snapshot
    client.close()


def start(team, user="lead"):
    call, target, _ = team
    preview = call(user, "/preview", **target)
    assert preview["can_start"] and not preview["id"]
    return call(user, "/start", revision=preview["revision"], **target)


def act(call, user, row, op, code=200, **kwargs):
    return call(user, f"/{row['id']}/act", code=code, revision=row["revision"], version=row["version"],
                op=op, **kwargs)


def test_preview_start_scope_and_read_receipt(team, engine):
    call, target, snapshot = team
    call(None, code=401)
    call("pm", "/preview", 422, **dict(target, kind="bugs"))
    call("pm", "/preview", 404, **dict(target, target_id=555555))
    preview = call("qa2", "/preview", **target)
    assert not preview["can_start"] and not call("lead")["flows"]
    assert preview["steps"][0]["owner"] == "qa2"
    rev = preview["revision"]
    call("qa2", "/start", 403, **target, revision=rev)
    call("admin", "/start", 422, **target, revision=rev, actor="lead")
    call("lead", "/start", 409, **target, revision=rev-1)
    flow = start(team)
    assert not flow["steps"][0]["ops"] and flow["can_manage"]
    assert call("lead","/start",**target,revision=rev)["id"] == flow["id"]
    qa = call("qa2")
    assert qa["unread"] == 1 and qa["flows"][0]["mine"]
    assert len(qa["flows"]) == 1
    nid = qa["notices"][0]["id"]
    call("dev","/read",403,ids=[nid])
    call("qa2","/read",ids=[nid])
    assert call("qa2")["unread"] == 0
    with Session(engine) as db:
        p = db.get(Project, target["project_id"])
        roles = dict(p.settings["roles"])
        roles.pop(str(next(u.id for u in db.query(User) if u.username=="qa2")))
        p.settings = dict(p.settings,roles=roles)
        db.commit()
    assert call("qa2") == dict(flows=[],unread=0,notices=[])
    call("qa2","/preview",403,**target)
    call("qa2","/read",403,ids=[nid])


def test_home_inbox_tracks_live_step_once_even_after_notice_is_read(team, engine):
    call, target, _ = team
    flow = start(team)
    step = flow["steps"][0]

    def assigned(who):
        with Session(engine) as db:
            auth = {"Authorization": "Bearer " + create_token(db.query(User).filter_by(username=who).one())}
        with TestClient(app) as client:
            res = client.get("/api/platform/work-report", headers=auth)
            assert res.status_code == 200, res.text
            return [r for r in res.json().get("inbox", [])
                    if r.get("project_id") == target["project_id"]
                    and r.get("target_kind") == step["kind"] and r["target_id"] == step["id"]]

    call("qa2", "/read", ids=[call("qa2")["notices"][0]["id"]])
    rows = assigned("qa2")
    assert len(rows) == 1 and rows[0]["flow_id"] == flow["id"]
    assert not assigned("admin") and not assigned("lead")
    act(call, "qa2", flow, "task_finish", key=step["key"], result="回归通过")
    assert not assigned("qa2")


def test_execute_handoff_finish_and_replay(team, project, engine):
    call, target, snapshot = team
    flow = start(team)
    step = flow["steps"][0]
    for who in ["dev","admin","lead"]:
        act(call,who,flow,"task_finish",403,key=step["key"],result="代填")
    act(call,"qa2",flow,"task_finish",422,key=step["key"],result=" ")
    act(call,"qa2",flow,"task_finish",422,key=step["key"],result="x",id=99)
    act(call,"qa2",flow,"version_release",422)
    new = act(call,"qa2",flow,"task_finish",key=step["key"],result="回归通过")
    assert new["revision"] > flow["revision"] and new["version"] > flow["version"]
    assert new["steps"][0]["owner"] == "pm" and not new["mine"]
    assert snapshot()["stories"][0]["status"] == "测试完毕"
    assert call("pm")["unread"] == 1
    act(call,"qa2",flow,"task_finish",409,key=step["key"],result="重放")
    key = new["steps"][0]["key"]
    progress = dict(key=key, hours=1, remaining=0, note="核对退款")
    logged = act(call,"pm",new,"task_log",**progress)
    act(call,"pm",new,"task_log",409,**progress)
    assert len([r for r in snapshot()["logs"] if r["note"]=="核对退款"]) == 1
    done = act(call,"pm",logged,"task_finish",key=key,result="验收通过")
    assert done["status"] == "completed" and not done["steps"]
    assert snapshot()["stories"][0]["status"] == "已验收"
    assert call("lead")["unread"] and len(done["history"]) >= 4
    act(call,"lead",done,"remind",409)
    assert not call("lead","/preview",**target)["can_start"]


def test_normal_delivery_changes_propagate_and_bugs_block(team, project, tested_sr):
    call, target, snapshot = team
    ids, post, _ = project
    story, dev, qa, acceptance = tested_sr
    flow = start(team)
    facts = dict(FACTS, category="迭代", source="迭代", environment="UAT", story_id=story["id"], task_id=dev["id"])
    bug = post("qa2","bug_create",**facts)
    assert call("dev")["unread"] == 1
    changed = call("dev")["flows"][0]
    assert any(s["kind"]=="bugs" and s["id"]==bug["id"] for s in changed["steps"])
    assert not any("task_finish" in s["ops"] for s in call("qa2")["flows"][0]["steps"])
    act(call,"lead",flow,"stop",409)
    bug = post("dev","bug_fix",bug,note="重试修复")
    assert not call("dev")["flows"][0]["mine"]
    post("qa2","bug_verify",bug,environment="UAT")
    post("qa2","task_finish",qa,result="回归通过")
    assert call("pm")["flows"][0]["mine"]
    post("pm","task_return",acceptance,task_id=dev["id"],note="验收退回")
    assert call("dev")["flows"][0]["mine"]


def test_scheduler_daily_dedup_and_stop(team, engine, monkeypatch):
    from app.services import collaboration as service
    call, target, _ = team
    due = date.today() + timedelta(days=7)
    at = datetime.combine(due,time(8,59))
    monkeypatch.setattr(service,"now",lambda:at)
    flow = start(team)
    service.run_automatic(engine)
    assert call("qa2")["unread"] == 1
    at += timedelta(minutes=1)
    service.run_automatic(engine)
    service.run_automatic(engine)
    assert call("qa2")["unread"] == 2
    assert "催办" in call("qa2")["notices"][0]["text"]
    current = call("lead")["flows"][0]
    act(call,"qa2",current,"remind",403)
    act(call,"lead",current,"remind",409)
    at += timedelta(days=1)
    reminded = act(call,"pm",current,"remind")
    service.run_automatic(engine)
    assert call("qa2")["unread"] == 3
    act(call,"qa2",reminded,"stop",403)
    stopped = act(call,"release",reminded,"stop")
    assert stopped["status"] == "stopped" and not stopped["steps"]
    count = call("qa2")["unread"]
    at += timedelta(days=1)
    service.run_automatic(engine)
    assert call("qa2")["unread"] == count
    assert start(team)["id"] != flow["id"]


def test_natural_language_is_read_only(team, project):
    call, target, _ = team
    from app.db import get_db
    dbgen = app.dependency_overrides[get_db]()
    db = next(dbgen)
    try:
        lead = db.query(User).filter_by(username="lead").one()
        headers = {"Authorization":"Bearer "+create_token(lead)}
        with_client = TestClient(app)
        for q, intent in [("我要催办","collaboration"),("我的协作","collaboration"),
                          ("启动需求 #123 协作","progress"), ("启动版本 V3.2 协作","readiness")]:
            reply=with_client.post("/api/home/assistant",headers=headers,json={"question":q}).json()
            assert reply["intent"] == intent
        assert not call("lead")["flows"]
    finally:
        dbgen.close()


def test_stopped_flow_rejects_stale_start(team):
    call,target,_ = team
    row = start(team)
    act(call,"pm",row,"stop")
    call("lead","/start",409,**target,revision=row["revision"])
    assert len(call("lead")["flows"])==1
    assert start(team)["id"]!=row["id"]


def test_private_receipt_vs_team_history(team):
    call,_,_ = team
    row = start(team)
    act(call,"pm",row,"remind")
    public = call("peer")
    private = call("qa2")
    assert public["notices"]==[] and len(private["notices"])==2
    assert all(n["text"] not in str(public["flows"][0]["history"]) for n in private["notices"])
    assert "催办" in str(public["flows"][0]["history"])


def test_shared_due_item_across_version_story_and_process_restart(team, engine, monkeypatch):
    from app.services import collaboration as service
    call,target,snapshot = team
    date_due = date.today() + timedelta(days=7)
    at = datetime.combine(date_due,time(9,0))
    monkeypatch.setattr(service,"now",lambda:at)
    row = start(team)
    vid = snapshot()["versions"][0]["id"]
    version = call("lead","/start",**dict(target,kind="versions",target_id=vid),revision=row["revision"])
    assert version["steps"][0]["key"]==row["steps"][0]["key"]
    service.run_automatic(engine)
    engine.dispose()  # New pool, same isolated ledger. Daily receipts must survive reconnection.
    service.run_automatic(engine)
    notices = call("qa2")["notices"]
    assert sum("催办" in n["text"] for n in notices)==1
    assert len(notices)==3  # two distinct subscriptions and one shared nudge
    at+=timedelta(days=1)
    act(call,"lead",version,"remind")
    act(call,"lead",row,"remind",409)
    service.run_automatic(engine)
    assert sum("催办" in n["text"] for n in call("qa2")["notices"])==2


def test_concurrent_submission_once(team):
    from concurrent.futures import ThreadPoolExecutor
    call,_,snapshot=team
    row=start(team)
    args=dict(op="task_log",revision=row["revision"],version=row["version"],
              key=row["steps"][0]["key"],hours=1,remaining=0,note="并发登记")
    def submit(_):
        from app.db import get_db
        dbgen=app.dependency_overrides[get_db]()
        db=next(dbgen)
        try:
            actor=db.query(User).filter_by(username="qa2").one()
            token = create_token(actor)
        finally:
            dbgen.close()
        return TestClient(app).post(f"{PATH}/{row['id']}/act",
                    headers={"Authorization":"Bearer "+token},json=args).status_code
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(submit,[0,1]))==[200,409]
    assert sum(log["note"]=="并发登记" for log in snapshot()["logs"])==1


def test_badge_poll_excludes_details_and_read_notices(team, engine):
    call,target,_=team
    row=start(team)
    data=call("qa2",brief=True)
    assert data==dict(flows=[dict(id=row["id"],status="active",**target)],notices=[],unread=1)
    call("qa2","/read",ids=[call("qa2")["notices"][0]["id"]])
    assert not call("qa2",brief=True)["unread"]
    act(call,"lead",row,"stop")
    assert not call("qa2",brief=True)["flows"]


def test_dispatch_mark_pauses_until_explicit_restore(team, project, tested_sr, engine, monkeypatch):
    from app.services import collaboration as service
    _,post,_=project
    _,_,qa,_=tested_sr
    call,target,_=team
    row=start(team)
    post("lead","dispatch_mark",qa,mark="暂不做")
    monkeypatch.setattr(service,"now",lambda:datetime.combine(date.today()+timedelta(days=9),time(12)))
    service.run_automatic(engine)
    suspended=call("qa2")
    assert suspended["unread"]==1 and suspended["flows"][0]["steps"]==[]
    row=call("lead")["flows"][0]
    act(call,"lead",row,"remind",409)
    post("lead","dispatch_mark",qa,mark="")
    assert call("qa2")["flows"][0]["mine"]
    service.run_automatic(engine)
    assert call("qa2")["unread"]==3
