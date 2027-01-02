"""Actor-bound source metadata for actual model attempts. All data is synthetic."""
import base64
import json
from types import SimpleNamespace as NS

from app.ai_platform import activity, gateway
from app.db import SessionLocal
from app.models import EnterpriseSource
from test_core import client
from test_enterprise import offline
from test_home_shelf import account
from test_feature_specs import isolate_features
from test_knowledge_acl import TITLE, TEXT, add, grant, policy, ACL

BASE = "/api/platform/my-activity"


def test_redacted_projection():
    from app.ai_platform import activity_sources
    source = activity_sources.describe(dict(id="ek:123:4:2", title="退款规则 <think>NEVER</think> user@example.com",
        text="NEVER", url="https://private/NEVER", location="第 25 行", knowledge_type="PRD", reasoning="NEVER"), "match")
    assert source == dict(kind="prd", id="ek:123:4:2", title="退款规则 [已脱敏]", revision=4,
                          usage="match", location="第 25 行")
    assert activity_sources.describe(dict(id="br:8:1", title="退票时限"))["kind"] == "rule"
    assert activity_sources.describe(dict(id="ek:1:1:1", title="退票时限"))["kind"] == "knowledge"
    assert "id" not in activity_sources.describe(dict(id="https://private/NEVER", title="资料"))


def test_live_finishing_and_saved_sources_are_actor_bound_and_rechecked(client, monkeypatch):
    auth, uid = account(client, "activity_source_pm", "PM")
    doc = add(client, monkeypatch)
    ref = f"ek:{doc['id']}:1:1"
    version = grant(client, uid)
    def check():
        r = client.get(path, headers=auth)
        assert r.status_code == 200 and "no-store" in r.headers["Cache-Control"]
        assert TEXT not in r.text and "NEVER" not in r.text
        assert r.json()["unavailable"] == 1
        source, = r.json()["sources"]
        assert source["title"] == TITLE and source["usage"] == "context" and source["revision"] == 1
        assert client.get(path).status_code == 404  # even an administrator cannot read another actor's call
    with gateway.track("activity_source_pm", "NEVER") as records:
        with gateway.meter("local", "fixture", "product.answer", "NEVER", [ref, "NEVER"]):
            item = client.get(BASE, headers=auth).json()["running"][0]
            assert TITLE not in str(item) and item["references"] == 2
            path = f"{BASE}/{item['id']}/sources"
            check()
        check()
    check()
    grant(client, uid, "none", revision=version)
    denied = client.get(path, headers=auth)
    assert denied.json() == {"sources": [], "unavailable": 2}
    assert ref not in denied.text and TITLE not in denied.text
    assert len(records) == 1


def test_stale_revisions_and_summary_do_not_reveal_originals(client, monkeypatch):
    auth, uid = account(client, "activity_summary", "PM")
    doc = add(client, monkeypatch)
    ref = f"ek:{doc['id']}:1:"
    grant(client, uid, "answer")
    assert client.put(ACL + "/document", json=policy(doc, summary="仅提供问答摘要")).is_success
    with gateway.track("activity_summary") as records:
        with gateway.meter("local", "fixture", "product.answer", "test", [ref+"summary", ref+"1"]):
            pass
    path = f"{BASE}/{records[0].id}/sources"
    r = client.get(path, headers=auth)
    assert TITLE not in r.text and TEXT not in r.text and ref not in r.text
    assert r.json() == dict(sources=[dict(title="已核准的问答摘要", kind="knowledge", usage="context")], unavailable=1)
    for position in (0, 1):
        assert client.get(f"{path}/{position}", headers=auth).status_code == 404
    with SessionLocal() as db:
        db.get(EnterpriseSource, doc["id"]).revision += 1
        db.commit()
    assert client.get(path, headers=auth).json() == dict(sources=[], unavailable=2)


def test_receipt_links_by_attempt_only_and_ignores_blocked_runs(client):
    state = NS(metrics_actor="admin")
    with gateway.collect("admin", request_state=state) as runs:
        with gateway.meter("local", "fixture", "guide.answer", "NEVER", ["guide:NEVER"]):
            pass
    payload = base64.b64decode(activity.receipt(state))
    item, = json.loads(payload)["events"]
    assert b"NEVER" not in payload and item["id"] == runs[0].id
    runs[0].status = "blocked"
    gateway.persist(runs, "admin")
    assert client.get(f"{BASE}/{item['id']}/sources").status_code == 404
    assert client.get(f"{BASE}/{item['id']}/sources/0").status_code == 404


def _local(monkeypatch, answer):
    from app.services import llm
    monkeypatch.setattr(llm.settings, "LOCAL_CHAT_MODEL", "fixture")
    monkeypatch.setattr(llm.ollama, "complete", lambda **kw: NS(choices=[NS(
        message=NS(content=answer), finish_reason="stop")]))


def _read(client, response, label):
    assert response.is_success, response.text
    events = json.loads(base64.b64decode(response.headers["X-AI-Activity"]))["events"]
    event = next(e for e in events if e["label"] == label)
    assert event["references"] > 0 and event["status"] == "ok"
    return f"{BASE}/{event['id']}/sources"


def test_guide_shows_registered_chapters_not_just_the_final_citation(client, monkeypatch):
    _local(monkeypatch, '{"answer":"请核对矩阵。","sources":["matrix"]}')
    r = client.post("/api/guide/ask", data={"question": "为什么我的测试点覆盖矩阵导出时报错 E509？"},
                    headers={"X-AI-Mode": "local"})
    path = _read(client, r, "操作指引问答")
    sources = client.get(path).json()["sources"]
    assert len(sources) > 1 and all(s["kind"] == "guide" and s["usage"] == "context" for s in sources)
    assert any("覆盖矩阵" in s["title"] for s in sources)
    from app.services.operation_guide import BY_ID
    reader = next(s["reader"] for s in sources if s["title"] == BY_ID["matrix"]["title"])
    assert "覆盖矩阵" in client.get(reader).json()["body_text"]
    monkeypatch.setitem(BY_ID["matrix"], "title", "换版后NEVER")
    replay = client.get(path)
    assert "NEVER" not in replay.text and replay.json()["unavailable"] == 1
    assert client.get(reader).status_code == 404


def test_partial_guide_inputs_are_not_misrepresented_as_whole_chapters():
    from app.ai_platform import activity_sources
    from app.services.operation_guide import BY_ID
    title = BY_ID["matrix"]["title"]
    key = activity_sources.guide_pin("matrix", title)
    data = activity_sources.details(None, "admin", "guide.image", [key, key])
    assert len(data["sources"]) == 1 and data["unavailable"] == 0
    assert data["sources"][0]["location"] == "仅标题"


def test_home_upload_never_stores_file_names_or_excerpts_in_sources(client, monkeypatch):
    from test_home_documents import upload
    _local(monkeypatch, '{"answer":"有条件退款","lines":[1]}')
    r = upload(client, "NEVER-PRD.md", "# 退款限定条件\n第二行NEVER", headers={"X-AI-Mode":"local"}, use_model=True)
    path = _read(client, r, "首页文档分析")
    result = client.get(path)
    assert "NEVER" not in result.text and "退款限定条件" not in result.text
    assert result.json()["sources"] == [dict(kind="prd", title="本次上传的 PRD", location="第 1–2 行", usage="context")]
    assert client.get(path+"/0").status_code == 404


def test_archive_context_does_not_follow_edits(client, monkeypatch, isolate_features):
    from app.models import ArchiveDocument
    _local(monkeypatch, "参考 [文档1]。")
    path = "/api/enterprise/archive"
    doc = client.post(path, json=dict(title="历史退票规则", body_text="样例原文NEVER")).json()
    response = client.post(path+"/analyze", headers={"X-AI-Mode":"local"}, json={
        "doc_ids": [doc["id"]], "mode": "summarize"})
    detail = _read(client, response, "历史文档分析")
    result = client.get(detail)
    assert "NEVER" not in result.text and "历史退票规则" in result.text
    link = result.json()["sources"][0]["reader"]
    assert "样例原文NEVER" in client.get(link).json()["body_text"]
    with SessionLocal() as db:
        row = db.get(ArchiveDocument, doc["id"])
        row.title = "替换后的版本"
        db.commit()
    assert client.get(detail).json() == dict(sources=[], unavailable=1)
    assert client.get(link).status_code == 404


def test_editor_question_uses_a_registered_scene_and_links_the_current_draft(client, monkeypatch, isolate_features):
    _local(monkeypatch, "请补充例外情况。")
    feature = client.post("/api/enterprise/features", json={
        "library_id":1, "product":"会员卡", "name":"示例退票草案", "current_prd":"保存的内容NEVER"}).json()
    r = client.post(f"/api/enterprise/features/{feature['id']}/ask", headers={"X-AI-Mode":"local"},
                    json={"question":"请确认例外", "current_prd":"未保存NEVER"})
    path = _read(client, r, "PRD 问答")
    detail = client.get(path)
    assert "NEVER" not in detail.text and "示例退票草案" in detail.text and "编辑中" in detail.text
    assert "reader" not in detail.json()["sources"][0]
    assert client.get(path+"/0").status_code == 404


def test_learning_context_keeps_the_public_only_filter(client, monkeypatch):
    from test_product_stream import QUESTION
    from app.models.knowledge import KnowledgePolicy
    from test_enterprise import sync, FEISHU
    from app.services import external_docs
    _local(monkeypatch, "可转赠 [1]")
    monkeypatch.setattr(external_docs, "fetch_feishu", lambda url: dict(title="示例转赠时限", text="示例转赠时限为三天"))
    doc = sync(client, [FEISHU+"LearnActivity"], allow_product=True, product="会员卡").json()["items"][0]
    assert client.put(ACL+"/document", json=policy(doc, level="public")).is_success
    r = client.post("/api/platform/product/learn", headers={"X-AI-Mode":"local"}, json=QUESTION)
    path = _read(client, r, "产品问答")
    assert "示例转赠时限" in client.get(path).text
    link = client.get(path).json()["sources"][0]["reader"]
    assert "为三天" in client.get(link).json()["body_text"]
    with SessionLocal() as db:
        db.get(KnowledgePolicy, doc["id"]).level = "internal"
        db.commit()
    assert client.get(path).json() == dict(sources=[], unavailable=1)
    assert client.get(link).status_code == 404


def test_business_rule_links_are_pinned_to_the_authorized_head(client):
    from test_business_rules import create, publish
    from app.models.business_rules import BusinessRule
    row = publish(client, create(client, code="trace-demo-refund"))
    with gateway.track("admin") as runs:
        with gateway.meter("local", "fixture", "product.answer", "test", [f"br:{row['id']}:1"]):
            pass
    path = f"{BASE}/{runs[0].id}/sources"
    try:
        result = client.get(path)
        assert "退票时限" in result.text and "24 小时" not in result.text
        link = result.json()["sources"][0]["reader"]
        assert "24 小时" in client.get(link).json()["body_text"]
        with SessionLocal() as db:
            db.get(BusinessRule, row["id"]).deployed = None
            db.commit()
        assert client.get(path).json() == dict(sources=[], unavailable=1)
        assert client.get(link).status_code == 404
    finally:
        from app.models.business_rules import RuleVersion
        with SessionLocal() as db:
            db.query(RuleVersion).filter_by(rule_id=row["id"]).delete()
            db.query(BusinessRule).filter_by(id=row["id"]).delete()
            db.commit()


def test_metadata_query_honors_the_task_library_and_project(client, monkeypatch):
    from app.ai_platform import activity_sources
    from test_knowledge_acl import PROJECT
    doc = add(client, monkeypatch)
    key = f"ek:{doc['id']}:1:1"
    with SessionLocal() as db:
        def read(library_id, project):
            return activity_sources.resolve(db, "admin", [key], qa_scope={
                "library_id":library_id, "project":project, "product":"", "version":""})
        assert not read(1, "") and not read(2, PROJECT)
        assert read(1, PROJECT)[key]["title"] == TITLE


def test_prd_error_and_titles_are_safe(client, monkeypatch, isolate_features):
    from app.services import llm, external_docs
    from test_enterprise import sync, FEISHU
    monkeypatch.setattr(external_docs, "fetch_feishu", lambda url: dict(title="次卡 admin@example.com", text="次卡退款规则"))
    assert sync(client, [FEISHU+"EditorActivity"], allow_product=True, product="会员卡").is_success
    feature = client.post("/api/enterprise/features", json={
        "library_id":1, "product":"会员卡", "name":"次卡退款规则", "current_prd":"次卡退款规则"}).json()
    def ask():
        return client.post(f"/api/enterprise/features/{feature['id']}/ask", json={"question":"次卡退款规则"})
    monkeypatch.setattr(llm, "chat_client", lambda: None)
    response = ask()
    assert response.json()["sources"] and "admin@example.com" not in response.text
    monkeypatch.setattr(llm, "chat_client", lambda: object())
    def fail(*args, **kwargs):
        raise RuntimeError("NEVER")
    monkeypatch.setattr(gateway, "complete", fail)
    response = ask()
    assert response.status_code == 502 and "NEVER" not in response.text


def test_incremental_synthesis_includes_the_prior_prd_without_renumbering(client, monkeypatch, isolate_features):
    from test_feature_specs import ARCHIVE, FEAT
    _local(monkeypatch, "沿用现行口径 [文档1]。")
    doc = client.post(ARCHIVE, json=dict(title="原路退款说明", body_text="历史文本NEVER")).json()
    feature = client.post(FEAT, json=dict(library_id=1, product="会员卡", name="退款审批",
                                         current_prd="现行文本NEVER", doc_ids=[doc["id"]])).json()
    url = f"{FEAT}/{feature['id']}"
    response = client.post(url + "/synthesize", json={"library_id": 1}, headers={"X-AI-Mode": "local"})
    path = _read(client, response, "合成现行 PRD")
    record = client.get(path).json()
    assert [s["kind"] for s in record["sources"]] == ["archive", "prd"]
    assert response.json()["docs"][0]["index"] == 1
    prior = record["sources"][1]
    assert prior == dict(response.json()["prior_prd"], reader=path+"/1")
    assert "现行文本NEVER" in client.get(prior["reader"]).json()["body_text"]
    assert "退款审批" in str(record) and "NEVER" not in str(record)
    assert client.put(url, json={"library_id": 1, "current_prd": "已换版"}).is_success
    assert client.get(path).json() == dict(sources=record["sources"][:1], unavailable=1)
    assert client.get(prior["reader"]).status_code == 404
