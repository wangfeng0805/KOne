"""Bug 流转使用独立项目、独立成员令牌及每个用例自己的临时数据库。"""
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import Base, get_db
from app.main import app
from app.models import User
from app.services.auth import create_token


TEAM = {
    "pm": ["产品"], "pm2": ["产品"], "lead": ["研发负责人"],
    "dev": ["后端"], "peer": ["前端B"], "qa": ["测试", "前端C"], "qa2": ["测试"],
    "reporter": ["项目组"], "shared": ["公共账号", "项目组"], "release": ["发版"],
}
FACTS = dict(
    title="重复提交订单", category="线上生产", source="项目组", environment="生产", module="下单",
    impact="重复扣款", version="1.2", priority=1, company="示例公司", terminal="浏览器",
    probability="必现", occurred_at="2026-05-01T11:12", steps="连续提交两次", actual="生成两笔订单",
    expected="只生成一笔订单", screenshot="https://example.test/masked.png",
)


@pytest.fixture
def engine(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'bugs.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)

    def database():
        with Session(engine, autoflush=False, expire_on_commit=False) as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, database)
    yield engine
    engine.dispose()


@pytest.fixture
def project(engine):
    with Session(engine) as db:
        actors = {k: User(username=k, display_name=k, role="admin" if k == "admin" else "member",
                          password_hash="!") for k in ["admin", *TEAM]}
        db.add_all(actors.values())
        db.flush()
        ids = {k: v.id for k, v in actors.items()}
        auth = {k: {"Authorization": "Bearer " + create_token(v)} for k, v in actors.items()}
        db.commit()

    client = TestClient(app)
    payload = dict(
        op="project_create", title="缺陷回归", product="商品系统", pm=ids["pm"], lead=ids["lead"],
        shared=ids["shared"], release=ids["release"], modules=["下单", "发票"], qa_map={"下单": ids["qa"]},
        roles={str(ids[k]): roles for k, roles in TEAM.items()},
    )
    created = client.post("/api/delivery", headers=auth["admin"], json=payload)
    assert created.is_success, created.text
    p = created.json()["record"]
    revision = p["revision"]

    def post(who, op, row=None, *, denied=False, **fields):
        nonlocal revision
        body = dict(op=op, project_id=p["id"], revision=revision, **fields)
        if row:
            body["id"] = row["id"]
            if op == "bug_verify":
                body.setdefault("stage", row["status"])
                body.setdefault("note", "按步骤回归")
                body.setdefault("passed", True)
                body.setdefault("environment", "测试" if row["status"] != "待线上验证" else "生产")
        response = client.post("/api/delivery", headers=auth[who], json=body)
        if denied:
            assert response.status_code in (403, 404, 409, 422), response.text
            return
        assert response.is_success, response.text
        revision = response.json()["revision"]
        return response.json()["record"]

    def snapshot():
        return client.get("/api/delivery", params={"project_id": p["id"]}, headers=auth["pm"]).json()

    yield ids, post, snapshot
    client.close()


def test_project_production_requires_qa_shared_release_and_online(project):
    ids, post, snapshot = project
    for reporter in (0, ids["shared"], ids["admin"]):
        post("shared", "bug_create", reporter=reporter, **FACTS, denied=True)
    post("reporter", "bug_create", reporter=ids["pm"], **FACTS, denied=True)
    b = post("shared", "bug_create", reporter=ids["reporter"], **FACTS)
    assert (b["status"], b["assignee"], b["reporter"], b["type"]) == ("待分流", ids["lead"], ids["reporter"], "其他")
    assert b["severity"] == "一般" and b["end"] == ""
    post("lead", "bug_assign", b, fixer=ids["qa2"], denied=True)
    b = post("lead", "bug_assign", b, fixer=ids["dev"])
    post("peer", "bug_fix", b, note="代修", denied=True)
    b = post("dev", "bug_fix", b, note="增加防重", release_required=True, qa=ids["qa2"])
    assert (b["status"], b["assignee"]) == ("待测试", ids["qa"])
    post("release", "bug_release", b, version="1.3", note="跳过验证", denied=True)
    post("qa2", "bug_verify", b, denied=True)
    post("qa", "bug_verify", b, stage="待线上验证", denied=True)
    post("qa", "bug_verify", b, passed="false", denied=True)
    b = post("qa", "bug_verify", b)
    assert (b["status"], b["assignee"]) == ("待项目验证", ids["shared"])
    post("reporter", "bug_verify", b, denied=True)
    b = post("shared", "bug_verify", b)
    assert (b["status"], b["assignee"]) == ("待发版", ids["release"])
    post("release", "bug_release", b, note="未填版本", denied=True)
    b = post("release", "bug_release", b, version="1.3", note="发布记录 #123")
    assert (b["status"], b["assignee"], b["release_version"]) == ("待线上验证", ids["shared"], "1.3")
    post("shared", "bug_verify", b, environment="UAT", denied=True)
    b = post("shared", "bug_verify", b)
    assert b["status"] == "已关闭" and b["done_at"] and not b["assignee"]
    post("shared", "bug_verify", b, denied=True)
    assert any(e["target_id"] == b["id"] and "发布记录 #123" in e["note"] for e in snapshot()["events"])


def test_developer_who_is_module_tester_still_needs_a_separate_verifier(project):
    ids, post, _ = project
    b = post("reporter", "bug_create", **FACTS)
    b = post("lead", "bug_assign", b, fixer=ids["qa"])
    b = post("qa", "bug_fix", b, note="修正前端重复点击")
    assert (b["status"], b["assignee"]) == ("待分流", ids["lead"])
    post("lead", "bug_route", b, qa=ids["qa"], denied=True)
    b = post("lead", "bug_route", b, qa=ids["qa2"])
    post("qa", "bug_verify", b, denied=True)
    post("admin", "bug_verify", b, denied=True)
    b = post("qa2", "bug_verify", b)
    assert b["status"] == "待项目验证"


def test_no_release_needs_qa_pm_and_online_and_returns_to_original_fixer(project):
    ids, post, snapshot = project
    b = post("pm2", "bug_create", **dict(FACTS, source="产品", module="发票", severity="致命", end="2026-05-03"))
    assert (b["severity"], b["end"]) == ("致命", "2026-05-03")
    b = post("lead", "bug_assign", b, fixer=ids["dev"])
    for failed in ("待测试", "待产品验证", "待线上验证", None):
        b = post("dev", "bug_fix", b, note="修正配置", release_required=False)
        assert (b["status"], b["assignee"]) == ("待分流", ids["lead"])
        post("lead", "bug_verify", b, denied=True)
        post("lead", "bug_assign", b, fixer=ids["peer"], denied=True)
        post("lead", "bug_route", b, qa=ids["peer"], denied=True)
        b = post("lead", "bug_route", b, qa=ids["qa2"])
        for stage, who in (("待测试", "qa2"), ("待产品验证", "pm2"), ("待线上验证", "pm2")):
            assert (b["status"], b["assignee"]) == (stage, ids[who])
            if stage == failed:
                post(who, "bug_verify", b, passed=False, note="复现", denied=True)
                post(who, "bug_verify", b, passed=False, note="", evidence="脱敏日志", denied=True)
                b = post(who, "bug_verify", b, passed=False, note="复现", evidence="脱敏日志", fixer=ids["peer"])
                assert (b["status"], b["assignee"], b["fixer"]) == ("待修复", ids["dev"], ids["dev"])
                break
            b = post(who, "bug_verify", b)
    assert b["status"] == "已关闭" and b["reopens"] == 3
    assert sum("脱敏日志" in e["note"] for e in snapshot()["events"]) == 3


@pytest.mark.parametrize("acceptance", [True, False])
def test_daily_qa_in_original_environment_then_optional_acceptance(project, acceptance):
    ids, post, _ = project
    facts = dict(FACTS, category="非生产", source="联调", environment="UAT", acceptance=acceptance)
    b = post("reporter", "bug_create", **facts)
    assert (b["status"], b["assignee"]) == ("待分流", ids["lead"])
    b = post("lead", "bug_assign", b, fixer=ids["peer"])
    b = post("peer", "bug_fix", b, note="修正点击逻辑")
    post("qa", "bug_verify", b, environment="测试", denied=True)
    b = post("qa", "bug_verify", b, environment="UAT")
    if acceptance:
        assert (b["status"], b["assignee"]) == ("待验收", ids["reporter"])
        b = post("reporter", "bug_verify", b, environment="UAT")
    assert b["status"] == "已关闭"


def test_reject_mismatched_routes_and_invalid_facts(project):
    _, post, snapshot = project
    for invalid in (
        {"category": "迭代", "source": "迭代", "environment": "UAT"},
        {"category": "非生产", "source": "联调", "environment": "生产"},
        {"category": "非生产", "source": "迭代", "environment": "UAT"},
        {"category": "非生产", "source": "演示", "environment": "测试", "task_id": 77},
        {"environment": "UAT"}, {"source": "产品"}, {"module": "其他项目模块"},
        {"severity": "越界"}, {"end": "2026-02-30"}, {"priority": 0}, {"occurred_at": "2026-02-29T18:11"}, {"occurred_at": "2026-03-01T18:11:10"},
        {"screenshot": "javascript:alert(1)"}, {"screenshot": "https://user:pass@example.test/x"},
        {"expected": ""}, {"steps": ""}, {"terminal": ""}, {"company": ""}, {"actual": ""},
    ):
        post("reporter", "bug_create", **dict(FACTS, **invalid), denied=True)
    assert not snapshot()["bugs"]


def build_ready_story(project):
    ids, post, snapshot = project
    start, end = date.today().isoformat(), (date.today() + timedelta(days=7)).isoformat()
    version = post("pm", "version_create", title="1.4", date=end)
    sprint = post("pm", "iteration_create", title="冲刺", goal="防重", version_id=version["id"], start=start, end=end)
    req = post("reporter", "request_create", title="订单", customer="示例", description="防重复",
               expected="单笔", assignee=ids["pm"], priority=1)
    if req["status"] == "待认领":
        post("pm", "request_claim", req)
    story = post("pm", "story_create", request_id=req["id"], title="订单防重", description="防重复提交",
                 criteria="单笔", module="下单", ui=False, priority=1, iteration_id=sprint["id"])
    post("pm", "story_submit", story, prd="连续点击只生成一笔订单", prototype="https://example.test/prototype")
    post("lead", "story_review", story, passed=True, note="通过")
    post("dev", "story_design", story, design="按订单号去重")
    post("lead", "story_tech", story, passed=True, note="通过")
    common = dict(story_id=story["id"], size="小", priority=1, start=start, end=end, estimate=4)
    dev = post("lead", "task_create", type="后端", title="防重", assignee=ids["dev"], **common)
    qa = post("lead", "task_create", type="测试", title="验证", assignee=ids["qa2"], **common)
    acceptance = next(t for t in snapshot()["tasks"] if t["type"] == "产品验收")
    assert acceptance["assignee"] == ids["pm"] and acceptance["estimate"] == 1
    assert dev["title"].startswith("【后端】") and dev["assigned_by"] == ids["lead"]
    post("lead", "task_create", type="测试", title="重复测试", assignee=ids["qa"], **common, denied=True)
    post("dev", "task_log", dev, hours=4, remaining=0, note="提前开工", denied=True)
    post("pm", "iteration_start", sprint)
    post("dev", "task_finish", dev, result="未登记工时", denied=True)
    edit = dict(title="防重处理", assignee=ids["dev"], size="中", priority=1, start=start, end=end, estimate=5)
    updated = post("lead", "task_edit", dev, **edit)
    assert updated["remaining"] == 5 and updated["changes"] == 1
    post("dev", "task_log", dev, hours=4, remaining=0, note="已防重")
    post("lead", "task_edit", dev, **dict(edit, assignee=ids["qa"]), denied=True)
    post("admin", "task_log", dev, hours=1, remaining=0, note="代填", denied=True)
    post("admin", "task_finish", dev, result="代办", denied=True)
    post("dev", "task_finish", dev, result="功能完成")
    return story, dev, qa, acceptance


@pytest.fixture
def tested_sr(project):
    _, post, _ = project
    story, dev, qa, acceptance = build_ready_story(project)
    post("qa2", "task_log", qa, hours=2, remaining=2, note="验证中")
    return story, dev, qa, acceptance


def test_current_sr_even_in_uat_goes_to_task_executor_and_back_to_tester(project, tested_sr):
    ids, post, snapshot = project
    story, dev, qa, acceptance = tested_sr
    facts = dict(FACTS, category="迭代", source="迭代", environment="UAT", story_id=story["id"], task_id=dev["id"])
    for invalid in ({"task_id": qa["id"]}, {"module": "发票"}, {"story_id": 0}, {"task_id": 0},
                    {"category": "非生产", "source": "日常", "task_id": 0}, {"environment": "生产"}):
        post("qa2", "bug_create", **dict(facts, **invalid), denied=True)
    b = post("qa2", "bug_create", **facts)
    assert (b["status"], b["assignee"], b["fixer"]) == ("待修复", ids["dev"], ids["dev"])
    b = post("dev", "bug_fix", b, note="补充防重")
    assert (b["status"], b["assignee"]) == ("待测试", ids["qa2"])
    post("qa2", "task_finish", qa, result="仍有缺陷", denied=True)
    b = post("qa2", "bug_verify", b, environment="UAT", passed=False, note="仍重复", evidence="测试记录 3")
    assert (b["status"], b["assignee"]) == ("待修复", ids["dev"])
    b = post("dev", "bug_fix", b, note="修正过期时间")
    b = post("qa2", "bug_verify", b, environment="UAT")
    assert b["status"] == "已关闭" and b["reopens"] == 1
    post("qa2", "task_finish", qa, result="", denied=True)
    post("qa2", "task_finish", qa, result="通过", plan_id=909090, denied=True)
    post("qa2", "task_finish", qa, result="通过")
    assert snapshot()["stories"][0]["status"] == "测试完毕"
    post("pm", "task_return", acceptance, task_id=dev["id"], note="金额需修正")
    reopened = {t["id"]: t for t in snapshot()["tasks"]}
    assert reopened[dev["id"]]["spent"] == 4 and reopened[qa["id"]]["spent"] == 2
    assert reopened[qa["id"]]["status"] == "未开始"
    post("dev", "task_finish", dev, result="未重新登记", denied=True)


@pytest.mark.parametrize("destination,collection,foreign_key", [
    ("转工单", "tickets", "ticket_id"), ("转需求", "requests", "request_id"),
])
def test_triage_before_fix_preserves_both_records(project, destination, collection, foreign_key):
    ids, post, snapshot = project
    bug = post("reporter", "bug_create", **FACTS)
    bug = post("lead", "bug_clarify", bug, note="请确认预期行为")
    assert bug["status"] == "待产品澄清" and bug["assignee"] == ids["pm"]
    post("pm2", "bug_answer", bug, note="代为说明", denied=True)
    bug = post("pm", "bug_answer", bug, note="这是新增的业务规则")
    assert bug["status"] == "待分流" and bug["assignee"] == ids["lead"]
    bug = post("lead", "bug_transfer", bug, destination=destination, note="按产品说明处理")
    assert bug["status"] == "已关闭" and bug["resolution"] == destination
    data = snapshot()
    assert data["bugs"][0]["id"] == bug["id"]
    target = data[collection][0]
    assert target["bug_id"] == bug["id"] and bug[foreign_key] == target["id"]
    assert target["reporter"] == ids["reporter"]
    post("lead", "bug_transfer", bug, destination=destination, note="不能重复", denied=True)


def test_triage_type_change_cannot_redirect_confirmed_production_bug(project):
    ids, post, _ = project
    bug = post("reporter", "bug_create", **FACTS)
    bug = post("lead", "bug_assign", bug, fixer=ids["dev"], type="代码错误")
    assert bug["type"] == "代码错误"
    post("dev", "bug_transfer", bug, destination="转工单", note="不能跳过", denied=True)
    b = post("dev", "bug_fix", bug, note="修正", release_required=True)
    post("qa", "bug_transfer", b, destination="转需求", note="不能跳过", denied=True)


def test_iteration_business_question_goes_to_pm_then_original_fixer_without_skipping_qa(project, tested_sr):
    ids, post, snapshot = project
    story, dev, qa, acceptance = tested_sr
    facts = dict(FACTS, category="迭代", source="迭代", environment="UAT",
                 story_id=story["id"], task_id=dev["id"])
    bug = post("qa2", "bug_create", **facts)
    for who in ("admin", "lead", "peer", "pm", "qa2"):
        post(who, "bug_clarify", bug, note="越权发起", denied=True)
    for invalid in ("", " ", "问" * 1001):
        post("dev", "bug_clarify", bug, note=invalid, denied=True)

    for question, answer in (("重复点击怎么处理？", "只创建一笔订单"), ("多久内去重？", "按订单号去重")):
        bug = post("dev", "bug_clarify", bug, note=question, assignee=ids["pm2"])
        assert (bug["status"], bug["assignee"], bug["question"], bug["answer"]) == (
            "待产品澄清", ids["pm"], question, "")
        assert (bug["task_id"], bug["fixer"]) == (dev["id"], ids["dev"])
        post("pm2", "bug_answer", bug, note="代答", denied=True)
        post("pm", "bug_answer", bug, note="   ", denied=True)
        post("dev", "bug_fix", bug, note="抢先提交", denied=True)
        post("pm", "bug_verify", bug, denied=True)
        post("pm", "bug_transfer", bug, destination="转工单", note="绕过", denied=True)
        post("qa2", "task_finish", qa, result="跳过待澄清问题", denied=True)
        post("pm", "task_log", acceptance, hours=1, remaining=0, note="提前验收", denied=True)
        bug = post("pm", "bug_answer", bug, note=answer, fixer=ids["peer"])
        assert (bug["status"], bug["assignee"], bug["fixer"], bug["answer"]) == (
            "待修复", ids["dev"], ids["dev"], answer)
        assert bug["reopens"] == 0
    history = [e for e in snapshot()["events"] if e["target_id"] == bug["id"]]
    assert [(e["creator"], e["note"]) for e in history[-4:]] == [
        (ids["dev"], "重复点击怎么处理？"), (ids["pm"], "只创建一笔订单"),
        (ids["dev"], "多久内去重？"), (ids["pm"], "按订单号去重")]
    post("qa2", "task_finish", qa, result="跳过修复与验证", denied=True)
    bug = post("dev", "bug_fix", bug, note="已按订单号去重")
    assert (bug["status"], bug["assignee"]) == ("待测试", ids["qa2"])
    post("qa2", "bug_clarify", bug, note="绕过测试", denied=True)
    bug = post("qa2", "bug_verify", bug, environment="UAT")
    assert bug["status"] == "已关闭"
    post("qa2", "task_finish", qa, result="通过")


def test_no_clarification_detour_for_confirmed_production_or_pending_qa(project):
    ids, post, _ = project
    bug = post("reporter", "bug_create", **dict(FACTS, module="发票"))
    bug = post("lead", "bug_assign", bug, fixer=ids["dev"])
    post("dev", "bug_clarify", bug, note="改走产品确认", denied=True)
    bug = post("dev", "bug_fix", bug, note="已修复")
    assert (bug["status"], bug["assignee"], bug["fixer"], bug["qa"]) == (
        "待分流", ids["lead"], ids["dev"], 0)
    post("lead", "bug_clarify", bug, note="跳过测试", denied=True)
    post("lead", "bug_transfer", bug, destination="转需求", note="跳过测试", denied=True)
    bug = post("lead", "bug_route", bug, qa=ids["qa"])
    assert (bug["status"], bug["assignee"]) == ("待测试", ids["qa"])


def test_iteration_bug_derives_release_and_cannot_point_to_another_version(project, tested_sr):
    _, post, snapshot = project
    story, dev, *_ = tested_sr
    expected = snapshot()["versions"][0]
    other = post("pm", "version_create", title="V2.0", date=expected["date"])
    fields = dict(FACTS, category="迭代", source="迭代", environment="测试",
                  story_id=story["id"], task_id=dev["id"])
    fields.pop("version")
    for bad in (dict(version="v2.0"), dict(version_id=other["id"]), dict(version_id=0)):
        post("qa2", "bug_create", **fields, **bad, denied=True)
    assert not snapshot()["bugs"]
    b = post("qa2", "bug_create", **fields)
    assert (b["version_id"], b["version"]) == (expected["id"], expected["title"])
    build = post("qa2", "bug_create", **fields, version="1.4-rc.2", version_id=expected["id"])
    assert (build["version_id"], build["version"]) == (expected["id"], "1.4-rc.2")


def test_unlinked_iteration_accepts_build_then_keeps_it_after_version_link(project, tested_sr):
    _, post, snapshot = project
    story, dev, *_ = tested_sr
    sprint = snapshot()["iterations"][0]
    target = sprint["version_id"]
    post("pm", "iteration_version", sprint, version_id=0)
    fields = dict(FACTS, category="迭代", source="迭代", environment="测试",
                  story_id=story["id"], task_id=dev["id"], version="daily-012")
    post("qa2", "bug_create", **fields, version_id=target, denied=True)
    post("qa2", "bug_create", **dict(fields, version=""), denied=True)
    b = post("qa2", "bug_create", **fields)
    assert (b["version_id"], b["version"]) == (0, "daily-012")
    post("pm", "iteration_version", sprint, version_id=target)
    assert snapshot()["bugs"][0]["version"] == "daily-012"
