from types import SimpleNamespace as NS

from test_core import client
from test_enterprise import sync, offline, FEISHU, library_space
from app.db import SessionLocal
from app.models import User, TestCase as Case
from app.services import external_docs, llm
from app.services.auth import create_token

BASE = "/api/platform"


def test_readonly_product(client, monkeypatch):
    monkeypatch.setattr(external_docs, "fetch_feishu", lambda url: dict(title="退票规则", text="退票手续费按实付金额计算"))
    cfg = client.get(BASE).json()
    assert "product" in cfg["agents"]
    space = library_space(client, cfg["spaces"])
    data = dict(space_id=space, question="退票手续费", domain="退款")
    ask = BASE + "/product"
    with SessionLocal() as db:
        before = db.query(Case).count()
        u = User(username="knowledge_reader", role="member", password_hash="unused")
        db.add(u)
        db.commit()
        auth = {"Authorization": "Bearer " + create_token(u)}
        uid = u.id
    assert client.post(ask, json=data, headers=auth).status_code == 403
    assert client.put(BASE + "/jobs", json={"user_id":uid,"jobs":["BA"]}, headers=auth).status_code == 403
    assert client.put(BASE + "/jobs", json={"user_id":uid,"jobs":["BA"]}).status_code == 200
    assert client.post(ask, json={**data, "tools":["write"]}).status_code == 422
    assert client.post(ask, json={**data, "space_id":"fake"}).status_code == 404
    sync(client,[FEISHU],domain="退款")
    assert client.post(ask,json=data).json()["sources"] == []
    doc = sync(client,[FEISHU+"A"],domain="退款",knowledge_type="PRD",allow_product=True).json()["items"][0]
    assert client.post(ask,json={**data,"domain":"支付"}).json()["sources"] == []
    result = client.post(ask,json=data,headers=auth).json()
    assert result["mode"] == "extract" and "实付" in result["sources"][0]["text"]
    follow = {**data, "conversation":result["conversation"],"question":"具体呢"}
    assert client.post(ask,json=follow).status_code == 404
    assert client.put("/api/enterprise/access/document", json=dict(
        library_id=1, source_id=doc["id"], revision=doc["revision"], expected=0,
        level="internal", allow_cloud=True, allow_original=True, summary="")).is_success
    def generate(**kw):
        assert "退票手续费" in str(kw["messages"]) and "tools" not in kw
        return NS(choices=[NS(message=NS(content="按实付计算 [1]"))],
                  usage=NS(prompt_tokens=100,completion_tokens=10))
    monkeypatch.setattr(llm,"chat_client",lambda:NS(chat=NS(completions=NS(create=generate))))
    assert client.post(ask,json=follow,headers=auth).json()["mode"] == "model"
    stats = client.get(BASE+"/metrics",headers=auth).json()
    assert stats["agents"]["product"]["input"] == 100 and "退票手续费" not in str(stats)
    client.post(f"/api/enterprise/sources/{doc['id']}/revoke",json={"revision":doc["revision"]})
    assert not client.post(ask,json=follow,headers=auth).json()["sources"]
    with SessionLocal() as db:
        assert db.query(Case).count() == before


def test_requirement_history(client):
    case = client.post("/api/cases",json={"title":"追踪用例","library_id":1,"requirement_ids":"#48155",
        "steps":[{"step":"输入","expected":"保存"}]}).json()
    rows = client.get(BASE+"/requirements",params={"external":"48155"}).json()["items"]
    assert any(row["case_id"]==case["id"] and row["revision"]==1 for row in rows)


def test_product_grant_keeps_qa_revision(client,monkeypatch):
    monkeypatch.setattr(external_docs,"fetch_feishu",lambda _:dict(title="票种",text="票种支持实名制"))
    doc = sync(client,[FEISHU]).json()["items"][0]
    url = f"/api/enterprise/sources/{doc['id']}/product"
    grant = dict(revision=doc["revision"],enabled=True,expected=False)
    assert client.post(url,json=grant).status_code == 200
    assert client.post(url,json=grant).status_code == 409
    assert client.post(url,json=dict(grant,enabled=False,expected=True)).json()["revision"] == doc["revision"]


def test_review_events(client,monkeypatch):
    from test_jobs import turn, story_turn
    from app.agent import loop
    from app.ai_platform.records import Feedback
    jid,_=story_turn(client, message="预售票增加核验")
    _,cards=turn(client,job_id=jid,card_action={"type":"confirm_generation"})
    def drafts(*args,**kwargs):
        yield dict(type="card",card=dict(type="case_drafts",items=[
            dict(title="核验"+str(i),steps=[dict(step="查票",expected="显示场次")],point_ids=["T01"])
            for i in range(4)]))
    monkeypatch.setattr(loop,"run_chat",drafts)
    _,cards=turn(client,job_id=jid,card_action={"type":"confirm_coverage","items":cards[0]["items"]})
    a,b,c,d=cards[0]["items"]
    b["title"]="核验实名"
    assert client.post(f"/api/jobs/{jid}/discard",json={"draft_id":c["draft_id"]}).is_success
    url=f"/api/jobs/{jid}/discard"
    assert client.post(url,json={"draft_ids":[a["draft_id"],"missing"]}).status_code==409
    for _ in range(2):
        assert client.post(url,json={"draft_ids":[c["draft_id"],d["draft_id"]]}).is_success
    payload=dict(job_id=jid,drafts=[a,b])
    for _ in range(2):
        assert client.post("/api/drafts/accept",json=payload).is_success
    with SessionLocal() as db:
        rows=db.query(Feedback).filter_by(job_id=jid).all()
        assert sorted(r.decision for r in rows)==["accepted","edited","rejected","rejected"]
        assert next(r for r in rows if r.decision=="edited").fields==["title"]


def test_gateway_policy(client, monkeypatch):
    import pytest
    from app.ai_platform import gateway
    from app.config import settings
    monkeypatch.setattr(settings, "AI_TASK_MODELS_JSON", '{"product.answer":"fixture"}')
    monkeypatch.setattr(settings, "AI_PRICES_JSON", '{"fixture":{"input":2,"output":4}}')
    with pytest.raises(ValueError):
        gateway.complete(None, "product.answer", tools=[])
    def call(**kwargs):
        assert kwargs["model"]=="fixture"
        return NS(usage=NS(prompt_tokens=1000,completion_tokens=500))
    with gateway.track("admin","price-test"):
        gateway.complete(NS(chat=NS(completions=NS(create=call))),"product.answer",messages=[])
    rows=client.get(BASE+"/metrics").json()["recent"]
    assert next(r for r in rows if r["trace"]=="price-test")["cost"] == .004


def test_legacy_upgrade(tmp_path,monkeypatch):
    from sqlalchemy import create_engine,text
    from app import db
    engine=create_engine("sqlite:///"+str(tmp_path/"legacy.db"))
    monkeypatch.setattr(db,"engine",engine)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE enterprise_sources (id INTEGER PRIMARY KEY, allow_ai BOOLEAN)"))
        conn.execute(text("INSERT INTO enterprise_sources VALUES (1,TRUE)"))
    db.ensure_schema()
    db.ensure_schema()
    with engine.connect() as conn:
        assert tuple(conn.execute(text("SELECT allow_ai,allow_product,domain,knowledge_type FROM enterprise_sources")).one())==(1,0,"","PRD")
    engine.dispose()
