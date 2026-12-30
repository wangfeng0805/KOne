"""Business knowledge has two independent heads: reviewed design and recorded deployment."""
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.ai_platform import gateway
from app.main import app
from app.models import FeatureSpec, Library, Profile, Space, User
from app.services import llm, prd_precheck_engine
from app.services.auth import create_token
from test_delivery_bugs import engine  # noqa: F401

BASE = "/api/business-rules"
RULE = dict(product="会员卡", code="refund-limit", title="退票时限", content="开场前 24 小时可退票",
            source="退票评审纪要第 3 条", owner="票务负责人")


@pytest.fixture
def team(engine, monkeypatch):
    monkeypatch.setattr(llm, "chat_client", lambda: None)
    clients = {}
    with Session(engine) as db:
        for username, jobs in [("admin", []), ("pm", ["PM"]), ("other", ["PM"]), ("qa", ["QA"]), ("dev", ["DEV"])]:
            u = User(username=username, password_hash="!", role="admin" if username == "admin" else "member")
            db.add(u)
            db.flush()
            db.add(Profile(user_id=u.id, jobs=jobs))
            clients[username] = TestClient(app, headers={"Authorization": "Bearer " + create_token(u)})
        for n in (1, 2):
            db.add(Library(id=n, name=f"库{n}"))
            db.add(Space(id=f"lib{n}", name=f"空间{n}", legacy_library=n))
        db.commit()
    # Product and QA roles alone confer no customer scope.
    admin = clients["admin"]
    for member in admin.get("/api/enterprise/access").json()["users"]:
        if member["username"] in {"pm", "qa"}:
            for project in ("试点", "甲"):
                assert admin.put("/api/enterprise/access/grant", json=dict(library_id=1, project=project,
                    user_id=member["id"], access="read", revision=0)).is_success
    return clients


def create(client, **fields):
    result = client.post(BASE, json=dict(RULE, **fields))
    assert result.status_code == 201, result.text
    return result.json()


def change(client, row, action, status=200, **fields):
    body = dict(library_id=row["library_id"], revision=row["revision"], action=action)
    response = client.post(f"{BASE}/{row['id']}", json=dict(body, **fields))
    assert response.status_code == status, response.text
    return response.json()


def publish(client, row, product=True):
    row = change(client, row, "approve", allow_ai=True, allow_product=product)
    return change(client, row, "deploy", evidence="上线单 #1")


def ask(client, status=200, **fields):
    params = dict(space_id="lib1", product="会员卡", question="退票时限")
    response = client.post("/api/platform/product", json=dict(params, **fields))
    assert response.status_code == status, response.text
    return response.json().get("sources", [])


def test_rule_acl_and_immutable_history(team):
    a, pm, qa = team["admin"], team["pm"], team["qa"]
    assert team["dev"].get(BASE).status_code == 403
    assert qa.post(BASE, json=RULE).status_code == 403
    assert pm.get(BASE + "?library_id=2").status_code == 403
    assert pm.post(BASE, json=dict(RULE, library_id=2)).status_code == 403
    assert pm.post(BASE, json=dict(RULE, module="错误模块")).status_code == 422
    assert a.post(BASE, json=dict(RULE, source="   ")).status_code == 422
    d = create(pm)
    assert d["draft"]["number"] == 1
    assert qa.get(BASE).json()["items"] == []
    assert team["other"].get(BASE).json()["items"] == []
    change(pm, d, "approve", 403)
    change(a, d, "approve", 404, library_id=2)
    history = f"{BASE}/{d['id']}/history"
    assert qa.get(history).status_code == 404
    assert a.get(history + "?library_id=2").status_code == 404
    change(a, d, "deploy", 409, evidence="发布 1")
    change(a, d, "approve", 422, allow_product=True)
    approved = change(a, d, "approve", allow_ai=True, allow_product=True)
    assert approved["approved"]["content"] == RULE["content"] and not approved["deployed"]
    assert not ask(a)
    change(a, d, "approve", 409)
    change(a, approved, "deploy", 422)
    online = change(a, approved, "deploy", evidence="发布 #123")
    assert online["deployed"]["number"] == 1
    assert ask(pm)[0]["text"] == RULE["content"]
    revision = dict(title=RULE["title"], owner="新负责人", content="开场前 72 小时可退票", source="新版评审")
    change(team["other"], online, "revise", 403, **revision)
    updated = change(pm, online, "revise", **revision)
    assert "72 小时" not in qa.get(BASE).text
    assert "72 小时" not in qa.get(history).text
    updated = change(a, updated, "approve", allow_ai=True, allow_product=True)
    assert updated["approved"]["number"] == 2 and updated["deployed"]["number"] == 1
    assert "24 小时" in ask(pm)[0]["text"]
    updated = change(a, updated, "deploy", evidence="发布 #124")
    assert "72 小时" in ask(pm)[0]["text"]
    assert [x["number"] for x in a.get(history).json()["items"]] == [2, 1]
    change(a, updated, "retire", evidence="策略下线")
    assert not ask(a)
    assert "策略下线" in a.get(history).text


def test_scope_and_conflicting_overrides(team):
    a = team["admin"]
    publish(a, create(a))
    assert a.post(BASE, json=dict(RULE, code="REFUND-LIMIT")).status_code == 409
    publish(a, create(a, project="示例客户", module="次卡", content="开场前 48 小时可退票"))
    d = create(a, project="示例客户", version="v3")
    assert "冲突" in str(change(a, d, "approve", 409))
    scope = dict(project="示例客户", module="次卡", version="v3", environment="生产")
    publish(a, create(a, content="开场前 96 小时可退票", **scope))
    assert "96 小时" in ask(a, **scope)[0]["text"]
    assert "48 小时" in ask(a, **dict(scope, environment="UAT"))[0]["text"]
    assert "24 小时" in ask(a, **dict(scope, project="另一客户"))[0]["text"]
    assert len(ask(a)) == 1
    assert not ask(a, space_id="*")
    assert not ask(a, space_id="lib2")
    assert not ask(a, knowledge_type="PRD")
    assert not ask(a, product="")
    assert not ask(a, domain="实名")
    publish(a, create(a, project="受限客户", content="不支持退票"), product=False)
    assert not ask(a, project="受限客户")
    opts = a.get("/api/platform").json()["spaces"][0]["options"]
    assert "示例客户" in opts["project"] and "受限客户" not in opts["project"]
    assert "生产" in opts["environment"] and "次卡" in opts["module"]


def test_ai_rechecks_authority_after_inference(team, monkeypatch):
    a = team["admin"]
    row = publish(a, create(a))
    monkeypatch.setattr(llm, "chat_client", lambda: object())
    calls = []

    def revoke(*args, **kwargs):
        calls.append(kwargs["messages"])
        change(a, row, "retire", evidence="撤销")
        raise RuntimeError("mock timeout")

    monkeypatch.setattr(gateway, "complete", revoke)
    ask(a, status=409)
    assert calls and "24 小时" in str(calls)
    assert not ask(a)


def test_prd_precheck_uses_authorized_design_before_deployment(team, engine, monkeypatch):
    a = team["admin"]
    row = change(a, create(a), "approve", allow_ai=True)
    with Session(engine) as db:
        now = datetime.now(timezone.utc)
        db.add(FeatureSpec(id=1, library_id=1, product="会员卡", name="退票", current_prd="开场前 12 小时可退票",
                           created_at=now, updated_at=now))
        db.commit()
    observed = []

    def read(actor, docs, rules):
        observed.extend(rules)
        return dict(mode="local", warnings=[])

    monkeypatch.setattr(prd_precheck_engine, "analyze", read)
    url = "/api/enterprise/features/1/precheck"
    args = dict(library_id=1, confirmed=True, expected_updated_at=now.isoformat())
    result = a.post(url, json=args)
    assert result.status_code == 200, result.text
    assert len(observed) == 1 and "24 小时" in observed[0]["text"] and observed[0]["documents"] == [1]
    assert not ask(a)
    change(a, row, "retire", evidence="撤回")
    observed.clear()
    fresh = a.post(url, json=args)
    assert fresh.json()["token"] != result.json()["token"] and not observed


def test_reviewed_prd_scope_dual_permission_and_revocation(engine, team, monkeypatch):
    from app.models.knowledge import PrdFile

    a, pm = team["admin"], team["pm"]
    base = change(a, create(a), "approve", allow_ai=True, allow_product=True)
    target = change(a, create(a, project="试点", version="v2", content="退票须提前 36 小时"), "approve", allow_ai=True)
    change(a, create(a, project="另一客户", content="退票须提前 7 天"), "approve", allow_ai=True, allow_product=True)
    change(a, create(a, environment="生产", content="线上退票须提前 3 天"), "approve", allow_ai=True, allow_product=True)
    with Session(engine) as db:
        now = datetime.now(timezone.utc)
        db.add(FeatureSpec(id=12, library_id=1, product="会员卡", name="退票", current_prd="核对退票时限",
                           project="试点", version="v2", created_at=now, updated_at=now))
        db.add(PrdFile(feature_id=12, owner_id=db.query(User.id).filter_by(username="pm").scalar()))
        db.commit()
    calls = []
    change_during = []

    def review(actor, docs, rules):
        calls.append([r["text"] for r in rules])
        if change_during:
            change(a, change_during.pop(), "retire", evidence="规则复核")
        return dict(mode="local", warnings=[])

    monkeypatch.setattr(prd_precheck_engine, "analyze", review)
    url = "/api/enterprise/features/12/precheck"
    args = dict(library_id=1, confirmed=True, expected_updated_at=now.isoformat())
    assert team["other"].post(url, json=args).status_code == 403
    assert pm.post(url, json=args).status_code == 200
    assert calls[-1] == []  # No fallback to a generic rule behind a restricted override.
    assert team["qa"].post(url, json=args).status_code == 200
    assert calls[-1] == ["退票须提前 36 小时"]
    change_during.append(target)
    result = a.post(url, json=args)
    assert result.status_code == 409 and "findings" not in result.text
    assert pm.post(url, json=args).status_code == 200
    assert calls[-1] == [base["approved"]["content"]]


def test_scope_resolution_separates_spaces_and_design_from_deployment(team):
    a, qa, pm = team["admin"], team["qa"], team["pm"]
    publish(a, create(a))
    publish(a, create(a, library_id=2, content="退票时限 1 天"))
    publish(a, create(a, project="甲", version="v2", content="退票时限 2 天"))
    d = change(a, create(a, project="甲", version="v2", module="次卡", content="退票时限 3 天"), "approve")
    scope = dict(product="会员卡", project="甲", version="v2", module="次卡")
    url = BASE + "/resolve"
    assert qa.get(url, params=scope).json()["items"][0]["content"] == "退票时限 2 天"
    assert pm.get(url, params=dict(scope, stage="approved")).json()["items"][0]["content"] == "退票时限 3 天"
    assert pm.get(url, params=dict(scope, library_id=2)).status_code == 403
    assert qa.get(url, params=dict(scope, library_id=2)).json()["items"][0]["content"] == "退票时限 1 天"
    assert ask(a, **scope)[0]["text"] == "退票时限 2 天"
    assert ask(a, **scope, space_id="lib2")[0]["text"] == "退票时限 1 天"
    change(a, d, "deploy", evidence="单号 2")
    assert not ask(a, **scope)
    assert not ask(a, environment="生产", knowledge_type="PRD")
    assert team["dev"].get(url, params=scope).status_code == 403
    assert team["qa"].post("/api/platform/product", json={"question": "退票", **scope}).status_code == 403


def test_product_rule_cites_exact_release_and_does_not_copy_to_private_memory(team, monkeypatch):
    from types import SimpleNamespace
    from app.services import user_memory

    a = team["admin"]
    row = publish(a, create(a, project="示例客户", environment="生产"))
    seen, recalled, recorded = [], [], []
    monkeypatch.setattr(llm, "chat_client", lambda: object())
    monkeypatch.setattr(user_memory, "recall_for_prompt", lambda *a, **k: (recalled.append("used") or [], "旧规则 10 天"))
    monkeypatch.setattr(user_memory, "record_from_turn_async", lambda *a, **k: recorded.append("stored"))

    def model(*args, **kwargs):
        seen.append(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="开场前 24 小时 [1]"))])

    monkeypatch.setattr(gateway, "complete", model)
    body = dict(space_id="lib1", product="会员卡", question="退票时限是多少", project="示例客户",
                environment="生产", knowledge_type="已上线规则")
    reply = a.post("/api/platform/product", json=body).json()
    assert reply["mode"] == "model" and reply["sources"][0]["revision"] == 1
    assert seen[0]["citations"] == [f"br:{row['id']}:1"]
    assert "生产" in str(seen[0]["messages"]) and "旧规则" not in str(seen[0]["messages"])
    assert not recalled and not recorded
    ask(a, 404, **dict(body, project="另一客户", conversation=reply["conversation"]))


def qa_task(*, owner="qa", product="会员卡", module="次卡", project="试点", version="v2", library=1):
    from types import SimpleNamespace

    confirmed = dict(hierarchy=dict(product=product, module_name=module), meta=dict(version=version))
    delegation = dict(employee="kasiqa", sources=["knowledge"], library_id=library)
    return SimpleNamespace(owner=owner, id="test", status="coverage",
                           state=dict(library_id=library, project=project, confirmed=confirmed, messages=[],
                                      attachment_ids=[], delegation=delegation))


def refund_point(**fields):
    return dict(dict(id="T01", point="开场前多久可退票？", action="待确认", source="退票时限",
                     dimension="功能", selected=False, unclear=True, suggestions=[], evidence_ids=[]), **fields)


def test_matrix_only_reads_authorized_qa_design(team, engine, monkeypatch):
    from app.services import business_rules, matrix

    a = team["admin"]
    change(a, create(a), "approve", allow_ai=True)
    target = change(a, create(a, module="次卡", project="试点", version="v2"), "approve", allow_ai=True)
    change(a, create(a, code="other-library", library_id=2), "approve", allow_ai=True)
    change(a, create(a, code="env", environment="UAT"), "approve", allow_ai=True)
    change(a, create(a, code="not-ai"), "approve")
    create(a, code="unapproved")
    key = f"br:{target['id']}:1"
    row = refund_point()
    with Session(engine) as db:
        job = qa_task()
        assert matrix._suggest(db, job, row) == [key]
        row["suggestions"] = [key]
        assert matrix.suggested_sources(db, job, [row])[key]["text"] == RULE["content"]
        assert not matrix.evidence(db, job, [key], strict=False)  # not a reusable shortlist entry
        for scope in [dict(version="v1"), dict(module=""), dict(project=""), dict(product="酒店预订"),
                      dict(library=2)]:
            other = qa_task(**scope)
            assert key not in matrix._suggest(db, other, row)
            assert not matrix.suggested_sources(db, other, [row])

        def forbidden(*args, **kwargs):
            pytest.fail("未明确授权本次任务读取独立规则")

        monkeypatch.setattr(business_rules, "resolve", forbidden)
        manual = qa_task()
        manual.state.pop("delegation")
        manual.state["design_sources"] = ["knowledge"]  # Personal hints do not grant access to approved designs.
        denied = qa_task()
        denied.state["delegation"]["sources"] = ["database"]
        internal = qa_task()
        internal.state["delivery_review"] = {"round_id": 1}
        mismatch = qa_task()
        mismatch.state["delegation"]["library_id"] = 2
        for job in [manual, denied, internal, mismatch, qa_task(product=""), qa_task(owner="pm"), qa_task(owner="gone")]:
            assert key not in matrix._suggest(db, job, row)
            assert not matrix.suggested_sources(db, job, [row])


def test_qa_auto_resolution_pins_design_until_human_acceptance(team, engine, monkeypatch):
    from fastapi import HTTPException
    from app.services import matrix, qa_model, resolution

    a = team["admin"]
    row = publish(a, create(a), product=False)
    updated = change(a, row, "revise", content="开场前 72 小时可退票。", title=RULE["title"],
                     source="评审结论", owner="票务负责人")
    updated = change(a, updated, "approve", allow_ai=True)
    key = f"br:{row['id']}:2"
    job = qa_task()
    point = refund_point()
    card = dict(type="coverage", revision=1, items=[point])
    job.state["messages"] = [dict(cards=[card])]
    calls = []

    def decide(task, payload):
        assert task == "resolve"
        calls.append(payload)
        return dict(decisions=[dict(action="新增", id="T01", source="rule:" + key, quote="开场前 72 小时可退票")])

    monkeypatch.setattr(qa_model, "ask", decide)
    with Session(engine) as db:
        point["suggestions"] = matrix._suggest(db, job, point)
        assert point["suggestions"] == [key]
        resolution.points(db, job, card)
        assert calls and "72 小时" in str(calls) and "24 小时" not in str(calls)
        assert card["pending_ids"] == [] and point["evidence_ids"] == [key]
        assert "72 小时" not in str(job.state)
        card["items"] = matrix.review(db, job, card, [point], 1)
        assert matrix.attach_context(db, job, card["items"])[0]["evidence"][0]["revision"] == 2
        draft = dict(point_ids=["T01"])
        data = dict(library_id=1, product="会员卡", module_name="次卡", projects=["试点"], version="v2")
        matrix.validate_acceptance(db, job, draft, data)
        for mismatch in [dict(library_id=2), dict(module_name=""), dict(projects=[]), dict(version="v3")]:
            with pytest.raises(HTTPException):
                matrix.validate_acceptance(db, job, draft, dict(data, **mismatch))
        change(a, updated, "retire", evidence="撤回")
        view = matrix.display(db, job, card)["items"][0]
        assert view["stale_evidence"] and not view["sources"]
        with pytest.raises(HTTPException):
            matrix.attach_context(db, job, card["items"])
        with pytest.raises(HTTPException):
            matrix.validate_acceptance(db, job, draft, data)


def test_qa_override_and_known_vendor_are_rechecked_per_point(team, engine):
    from fastapi import HTTPException
    from app.services import matrix

    a = team["admin"]
    base = change(a, create(a, title="深富士退票时限"), "approve", allow_ai=True)
    key = f"br:{base['id']}:1"
    job = qa_task()
    source = refund_point(source="富士智能文档", suggestions=[key], evidence_ids=[key])
    with Session(engine) as db:
        assert matrix._suggest(db, job, source) == [key]
        assert key in matrix.suggested_sources(db, job, [source])
        for other in [dict(source="博思高文档"), dict(source="未知系统"), dict(point="博思高允许退票吗？"),
                      dict(refinement={"system": "跨系统通用"})]:
            point = dict(source, **other)
            assert not matrix._suggest(db, job, point)
            assert not matrix.suggested_sources(db, job, [point])
            with pytest.raises(HTTPException):
                matrix.attach_context(db, job, [point])
        change(a, create(a, project="试点"), "approve")
        assert not matrix._suggest(db, job, source)
        assert not matrix.suggested_sources(db, job, [source])
        with pytest.raises(HTTPException):
            matrix.attach_context(db, job, [source])
