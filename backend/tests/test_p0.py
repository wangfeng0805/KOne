"""End-to-end safety and matching checks for the P0 assistant."""

from test_core import client, _xlsx
from test_jobs import checked_coverage, turn, story_turn


def test_match_and_recheck(client, monkeypatch):
    from app.db import SessionLocal
    from app.models import TestCase
    from app.services import advice, cases, coverage

    monkeypatch.setattr(cases, "search", lambda *a, **k: [])
    title = "销售BU单选项筛选生效"
    steps = [dict(step="选择一个销售 BU", expected="只显示所选 BU")]
    with SessionLocal() as db:
        db.add_all(
            [
                TestCase(title=title, precondition=f"打开报表 {r} 售票明细", library_id=1, steps=steps)
                for r in ("0105", "0106")
            ]
        )
        db.flush()
        rows = coverage.build_coverage(db, "admin", 1, [], {}, title)
        assert rows[0]["action"] == "待确认" and not rows[0]["selected"]
        assert not rows[0]["case_id"] and len(rows[0]["candidates"]) == 2
        hits = advice.compare(db, 1, dict(title="在 0106 售票明细只选一个销售 BU，核对筛选结果"))
        assert "0106" in hits[0]["precondition"]
        assert hits[0]["action"] == "复用"
        assert all(h["action"] != "复用" for h in hits[1:])
        assert (
            advice.compare(db, 1, dict(title=title, steps=[dict(step="选择", expected="禁止筛选")]))[0][
                "action"
            ]
            != "复用"
        )
        db.rollback()


def test_quality_import(client):
    rows = [["标题", "步骤", "预期"], ["核对海岛购票", "提交", "正常"], ["核对海岛购票", "提交", "正常"]]
    rows[0][0] = "用例名称"
    r = client.post(
        "/api/imports/excel", data={"dry_run": "true"}, files={"file": ("dup.xlsx", _xlsx(rows))}
    )
    assert r.status_code == 200, r.text
    info = r.json()["warnings"]
    assert any("预期" in str(w) for w in info)
    assert any("同批" in str(w) for w in info)
    r = client.post("/api/cases/check", json={"title": "空白用例", "steps": [{"step": "保存"}]})
    assert "预期" in str(r.json()["quality"])


def test_matrix_revise_accept_trace(client, monkeypatch):
    from app.agent import loop

    jid, _ = story_turn(client, message="允许导入预售票")
    _, cards = turn(client, job_id=jid, card_action={"type": "confirm_generation"})
    card = cards[0]
    first = card["items"][0]
    first.update(point="允许导入已付款的预售票")
    r = client.post(
        "/api/chat/stream",
        json={"job_id": jid, "card_action": {"type": "confirm_coverage", "items": card["items"]}},
    )
    assert r.status_code == 409
    r = client.post(f"/api/jobs/{jid}/matrix", json={"items": card["items"], "revision": card["revision"]})
    assert r.is_success, r.text
    updated = r.json()
    assert updated["revision"] > card["revision"]
    assert updated["items"][0]["point"] == first["point"]

    def fake(*args, **kw):
        yield {
            "type": "card",
            "card": {
                "type": "case_drafts",
                "items": [
                    {
                        "title": "预售票",
                        "steps": [{"step": "导入", "expected": "允许导入"}],
                        "point_ids": ["T01"],
                    }
                ],
            },
        }

    monkeypatch.setattr(loop, "run_chat", fake)
    _, cards = turn(
        client,
        job_id=jid,
        card_action=checked_coverage(client, updated),
    )
    d = cards[0]["items"][0]
    r = client.post("/api/drafts/accept", json={"job_id": jid, "drafts": [d]})
    assert r.is_success, r.text
    cid = r.json()["created"][0]
    trace = client.get(f"/api/cases/{cid}/trace").json()
    assert first["point"] in str(trace)
    assert "T01" in str(trace)


def test_citation_scope_revocation_and_prompt(client, monkeypatch):
    from app.agent import loop
    from app.services import external_docs, llm
    from test_enterprise import sync

    monkeypatch.setattr(llm, "embed_info", lambda: {"enabled": False, "provider": "off", "model": ""})
    monkeypatch.setattr(
        external_docs, "fetch_feishu", lambda url: dict(title="分次购票", text="特殊购票额度为 872 元")
    )
    source = sync(client, ["https://demo.feishu.cn/docx/Scoped777"], project="体验中心").json()["items"][0]

    def analyze(project):
        jid, _ = story_turn(client, message="特殊购票额度", project=project)
        _, cards = turn(client, job_id=jid, card_action={"type": "confirm_generation"})
        return jid, cards[0]["items"]

    outside, other = analyze("不同中心")
    assert not other[0]["sources"]
    jid, items = analyze("体验中心")
    hit = items[0]["sources"][0]
    items[0]["evidence_ids"] = [hit["id"]]

    def submit(job, points):
        return client.post(
            "/api/chat/stream",
            json=dict(job_id=job, card_action=dict(type="confirm_coverage", items=points)),
        )

    other[0]["evidence_ids"] = [hit["id"]]
    assert submit(outside, other).status_code == 409
    received = []

    def fake(*args, **kwargs):
        received.append(args[2])
        yield {
            "type": "card",
            "card": {
                "type": "case_drafts",
                "items": [
                    dict(
                        title="额度检查",
                        steps=[dict(step="提交", expected="额度为 872 元")],
                        point_ids=["T01"],
                    )
                ],
            },
        }

    monkeypatch.setattr(loop, "run_chat", fake)
    items[0]["sources"][0]["text"] = "篡改规则"
    action = checked_coverage(client, dict(job_id=jid, items=items, revision=1), save=True)
    action["items"][0]["sources"][0]["text"] = "篡改规则"
    assert client.post("/api/chat/stream", json=dict(job_id=jid, card_action=action)).is_success
    assert "篡改规则" not in received[0] and "872" in received[0]
    d = next(
        c
        for m in client.get("/api/jobs/" + jid).json()["messages"]
        for c in m["cards"]
        if c["type"] == "case_drafts"
    )["items"][0]
    assert d["projects"] == ["体验中心"]
    assert (
        client.post(
            "/api/drafts/accept", json=dict(job_id=jid, drafts=[dict(d, projects=["*"])])
        ).status_code
        == 409
    )
    assert client.post(
        "/api/enterprise/sources/" + str(source["id"]) + "/revoke", json=dict(revision=source["revision"])
    ).is_success
    assert client.post("/api/drafts/accept", json=dict(job_id=jid, drafts=[d])).status_code == 409
    saved = client.get("/api/jobs/" + jid).json()
    assert "特殊购票额度为 872 元" not in str(saved)


def test_long_sections_and_manual_exclusion(client):
    text = "。".join("海岛票价格规则序号" + str(i) for i in range(32))
    jid, _ = story_turn(client, message=text)
    _, cards = turn(client, job_id=jid, card_action={"type": "confirm_generation"})
    card = cards[0]
    assert card["total_parts"] == 2 and card["cursor"] == 1
    assert (
        client.post(
            "/api/chat/stream",
            json=dict(job_id=jid, card_action=dict(type="confirm_coverage", items=card["items"])),
        ).status_code
        == 422
    )
    card["items"][0]["exclusion"] = "本轮范围外"
    r = client.post("/api/jobs/" + jid + "/matrix", json=dict(items=card["items"], more=True))
    assert r.is_success, r.text
    final = r.json()
    assert final["cursor"] == final["total_parts"] and len(final["items"]) == 32
    assert "序号31" in final["items"][-1]["point"] and not final["items"][0]["selected"]
    assert (
        client.post("/api/jobs/" + jid + "/matrix", json=dict(items=card["items"], more=True)).status_code
        == 409
    )


def test_ignore_survives_rematch_and_only_selected_points_generate(client, monkeypatch):
    from app.agent import loop

    jid, _ = story_turn(client, message="允许上传头像。允许查询头像历史。允许下载历史头像。")
    _, cards = turn(client, job_id=jid, card_action={"type": "confirm_generation"})
    card = cards[0]
    assert len(card["items"]) >= 3
    for row in card["items"][1:]:
        # Even an obsolete selection must not override a later exclusion.
        row.update(exclusion="本轮忽略", selected=True)
    res = client.post(f"/api/jobs/{jid}/matrix", json={"items": card["items"], "revision": card["revision"]})
    assert res.is_success, res.text
    current = res.json()
    assert [r["id"] for r in current["items"] if r["selected"]] == ["T01"]
    prompts = []

    def fake_chat(*args, **kwargs):
        prompts.append(args[2])
        yield {"type": "card", "card": {"type": "case_drafts", "items": [
            {"title": "上传头像", "steps": [{"step": "上传", "expected": "成功"}], "point_ids": ["T01"]}
        ]}}

    monkeypatch.setattr(loop, "run_chat", fake_chat)
    _, drafts = turn(client, job_id=jid, card_action=checked_coverage(client, current))
    assert drafts[0]["items"][0]["point_ids"] == ["T01"]
    assert len(prompts) == 1 and '"T01"' in prompts[0]
    saved = client.get(f"/api/jobs/{jid}").json()
    matrix = next(c for m in saved["messages"] for c in m.get("cards", []) if c["type"] == "coverage")
    assert matrix["_submitted"] and len(matrix["items"]) == len(card["items"])
    for row in matrix["items"][1:]:
        assert row["exclusion"] == "本轮忽略" and not row["selected"]
        assert row["id"] not in prompts[0]


def test_revision_conflict_requires_review(client):
    title = "核验网络购票通道"
    case = dict(title=title, steps=[dict(step="核对", expected="显示购票通道")], projects=["web"])
    cid = client.post("/api/cases", json=case).json()["id"]
    jid, _ = story_turn(client, message=title, project="web")
    _, cards = turn(client, job_id=jid, card_action={"type": "confirm_generation"})
    row = cards[0]["items"][0]
    assert row["action"] == "复用" and not row["selected"]
    row["selected"] = True
    assert client.put(
        "/api/cases/" + str(cid), json=dict(case, title=title + "2", expected_revision=1)
    ).is_success
    response = client.post(
        "/api/chat/stream", json=dict(job_id=jid, card_action=dict(type="confirm_coverage", items=[row]))
    )
    assert response.status_code == 409
    assert client.get("/api/jobs/" + jid).json()["status"] == "coverage"


def test_matching_compares_business_conditions_and_assertions():
    from app.services.advice import comparison

    base = dict(
        title="按组织单选过滤",
        precondition="打开 0348 库存明细",
        steps=[{"step": "选择一个组织", "expected": "仅保留该组织的库存"}],
    )
    assert comparison(dict(title="0348 库存明细选择一个组织进行筛选"), base)[1] == "复用"
    assert comparison(dict(title="0348 库存明细选择多个组织进行筛选"), base)[1] != "复用"
    assert (
        comparison(dict(base, title="按组织单选过滤", precondition="打开 0349 库存明细"), base)[1] == "新增"
    )
    assert (
        comparison(dict(base, steps=[dict(step="选择一个组织", expected="显示所有库存")]), base)[1]
        != "复用"
    )
    assert comparison(dict(base, version="A"), dict(base, version="B"))[1] == "新增"
    assert (
        comparison(dict(title="按组织单选过滤", precondition="访客打开 0348 库存明细"), base)[1] != "复用"
    )


def test_manual_rules_honor_scope(client, monkeypatch):
    from app.services import external_docs, llm
    from test_enterprise import sync

    monkeypatch.setattr(llm, "embed_info", lambda: {"enabled": False, "provider": "off", "model": ""})
    monkeypatch.setattr(
        external_docs, "fetch_feishu", lambda url: dict(title="指定凭证", text="入场证件要求身份证原件")
    )
    source = sync(
        client, ["https://demo.feishu.cn/docx/Entry123"], project="项目票", allow_ai=False
    ).json()["items"][0]
    for project in ["项目票", "其他项目"]:
        r = client.post("/api/cases/check", json={"title": "入场证件要求", "projects": [project]})
        assert bool(r.json()["rules"]) == (project == "项目票")
    client.post(
        "/api/enterprise/sources/" + str(source["id"]) + "/revoke", json={"revision": source["revision"]}
    )


def test_recheck_invalidates_old_choice_and_rejects_old_payload(client):
    title = "对账清单校验明细"
    data = dict(title=title, projects=["商场"], steps=[dict(step="打开明细", expected="列出项目")])
    cid = client.post("/api/cases", json=data).json()["id"]
    jid, _ = story_turn(client, message=title, project="商场")
    _, cards = turn(client, job_id=jid, card_action={"type": "confirm_generation"})
    items = cards[0]["items"]
    items[0]["selected"] = True
    assert client.put(
        f"/api/cases/{cid}",
        json=dict(data, steps=[dict(step="打开明细", expected="禁止访问")], expected_revision=1),
    ).is_success
    out = client.post("/api/jobs/" + jid + "/matrix", json=dict(items=items, revision=1))
    assert out.is_success and not out.json()["items"][0]["selected"]
    assert (
        client.post(
            "/api/chat/stream",
            json=dict(job_id=jid, card_action=dict(type="confirm_coverage", items=items)),
        ).status_code
        == 409
    )


def test_product_and_role_conflicts_cannot_auto_reuse(client):
    from app.services.advice import comparison

    c = dict(title="只有员工有权核销", steps=[dict(step="核销", expected="员工可核销")])
    assert comparison(dict(c, product="产品A"), dict(c, product="产品B"))[1] == "新增"
    assert comparison(dict(c, precondition="会员"), dict(c, precondition="管理员"))[1] == "新增"


def test_explicit_threshold_conflict_requires_clarification(client, monkeypatch):
    from app.services import external_docs, llm
    from test_enterprise import sync

    monkeypatch.setattr(llm, "embed_info", lambda: {"enabled": False, "provider": "off", "model": ""})
    monkeypatch.setattr(
        external_docs, "fetch_feishu", lambda url: dict(title="票款退费规则", text="手续费为票款的 15%")
    )
    src = sync(client, ["https://demo.feishu.cn/docx/Conflict"], project="收费点").json()["items"][0]
    jid, _ = story_turn(client, project="收费点", message="手续费为票款的 10%")
    _, cards = turn(client, job_id=jid, card_action={"type": "confirm_generation"})
    row = cards[0]["items"][0]
    row["evidence_ids"] = [row["sources"][0]["id"]]
    row["selected"] = True
    r = client.post(
        "/api/chat/stream", json=dict(job_id=jid, card_action=dict(type="confirm_coverage", items=[row]))
    )
    assert r.status_code == 422 and "冲突" in r.text
    assert client.post(
        "/api/enterprise/sources/" + str(src["id"]) + "/revoke", json={"revision": src["revision"]}
    ).is_success


def test_direct_feishu_link(client, monkeypatch):
    from app.services import external_docs

    url = "https://demo.feishu.cn/docx/Product123"
    monkeypatch.setitem(
        external_docs.FETCHERS, "feishu", lambda url: dict(title="会员规则", text="积分支付时检查会员等级")
    )
    from test_jobs import story_fixture
    jid = story_fixture()
    assert client.post("/api/documents/read", json={"url": url, "job_id": jid}).is_success
    _, cards = turn(client, job_id=jid)
    assert url in cards[0]["meta"]["prd_doc"]
    _, cards = turn(client, job_id=jid, card_action={"type": "confirm_generation"})
    assert "积分支付" in str(cards[0]["items"])


def test_projectless_agent_excludes_named_cases(client, monkeypatch):
    from app.db import SessionLocal
    from app.agent import tools, loop
    from app.models import TestCase
    from app.services import cases

    with SessionLocal() as db:
        own = TestCase(library_id=1, title="专属规则", projects=["客户/专属"])
        db.add(own)
        db.flush()
        monkeypatch.setattr(cases, "search", lambda *a, **kw: [cases.brief(own, "")])
        ctx = tools.TurnContext(db, "admin", 1, None)
        assert "error" in tools.get_case(ctx, own.id)
        assert tools.search_cases(ctx, "专属规则")["count"] == 0
        assert loop._no_model_fallback(ctx, "专属规则")[2] == []
        ctx.project = "客户/专属"
        assert tools.get_case(ctx, own.id)["title"] == own.title
        db.rollback()


def test_shortlist_before_matrix_is_scoped_and_not_auto_cited(client, monkeypatch):
    from app.services import external_docs, llm, enterprise
    from test_enterprise import sync

    monkeypatch.setattr(llm, "embed_info", lambda: {"enabled": False, "provider": "off", "model": ""})
    monkeypatch.setattr(
        external_docs, "fetch_feishu", lambda url: dict(title="积分", text="青少年会员兑换限额")
    )
    src = sync(client, ["https://demo.feishu.cn/docx/YouthPolicy"], project="乐园").json()["items"][0]
    pid = client.post("/api/enterprise/search", json=dict(query="青少年", project="乐园")).json()["items"][
        0
    ]["id"]
    monkeypatch.setattr(enterprise, "retrieve", lambda *a, **kw: [])
    for project in ["其他", "乐园"]:
        jid, _ = story_turn(client, project=project, message="选择入场类型")
        action = dict(type="confirm_generation", shortlist=[pid])
        if project == "其他":
            assert (
                client.post("/api/chat/stream", json=dict(job_id=jid, card_action=action)).status_code
                == 409
            )
        else:
            _, cards = turn(client, job_id=jid, card_action=action)
            row = cards[0]["items"][0]
            assert row["sources"][0]["id"] == pid and not row["evidence_ids"]
            row["evidence_ids"] = [pid]
    assert client.post(
        "/api/enterprise/sources/" + str(src["id"]) + "/revoke", json={"revision": src["revision"]}
    ).is_success
    updated = client.post("/api/jobs/" + jid + "/matrix", json=dict(items=[row]))
    assert updated.is_success, updated.text
    assert not updated.json()["items"][0]["selected"] and not updated.json()["items"][0]["evidence_ids"]


def test_structured_point_fields_require_evidence(client, monkeypatch):
    from app.services import coverage
    from types import SimpleNamespace
    import json

    text = "白银会员在有效期内购票可享八折"
    jid, decision = story_turn(client, message=text)
    body = json.dumps(
        dict(
            points=[
                dict(
                    source_id=decision[0]["attachment_ids"][0],
                    quote=text,
                    point="验证白银会员购票优惠",
                    business_object="白银会员",
                    precondition="有效期内",
                    expected="可享八折",
                    operation="购票",
                )
            ]
        )
    )
    mock = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(
                create=lambda **kw: SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content=body))]
                )
            )
        )
    )
    monkeypatch.setattr(coverage.llm, "chat_client", lambda: mock)
    _, cards = turn(client, job_id=jid, card_action=dict(type="confirm_generation"))
    point = cards[0]["items"][0]
    assert point["expected"] == "可享八折" and point["precondition"] == "有效期内"
    assert point["operation"] == "购票" and point["business_object"] == "白银会员"


def test_disagreeing_refund_rules_require_review():
    from app.services.matrix import _conflicts

    rule = dict(id="fee", text="申请退款需收取手续费")
    assert _conflicts(dict(point="项目退款免手续费"), [rule]) == ["fee"]
    assert not _conflicts(dict(point="项目退款不收取手续费"), [dict(rule, text="免收手续费")])
    assert not _conflicts(dict(point="每笔收取手续费 10.00％"), [dict(rule, text="手续费为 10%")])


def test_fallback_retains_long_paragraph_tail(client):
    text = "订单核销流程" * 180 + "仅末段注明必须保留凭证"
    jid, _ = story_turn(client, message=text)
    _, cards = turn(client, job_id=jid, card_action=dict(type="confirm_generation"))
    assert "仅末段注明必须保留凭证" in str(cards[0]["items"])


def test_unmapped_document_is_visible_in_rule_map(client, monkeypatch):
    from app.services import coverage

    docs = []
    for name in ["文档甲", "文档乙"]:
        docs.append(
            client.post("/api/attachments", files={"file": (name + ".txt", name + "可以分批出票")}).json()[
                "id"
            ]
        )
    jid, _ = story_turn(client, attachment_ids=docs)

    def extract(inputs, *_):
        title = next(iter(inputs.values()))[0]
        return [("功能", point, title + " · 可以分批出票", False) for point in ("出票第一批", "出票第二批")]

    monkeypatch.setattr(coverage, "_model_points", extract)
    _, cards = turn(client, job_id=jid, card_action={"type": "confirm_generation"})
    card = cards[0]
    assert card["items"][0]["rule_id"] == card["items"][1]["rule_id"]
    assert card["parts"][1]["status"] == "未提取测试点"
