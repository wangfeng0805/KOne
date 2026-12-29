"""Role handoffs derived from the same ledger as the delivery UI, using a temporary DB."""
import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session, object_session

from app.models import User
from app.services.delivery import Entry, Project
from app.services.collaboration_rules import plan
from test_delivery_bugs import engine, project, tested_sr as qa_in_progress


@pytest.fixture
def team(engine):
    with Session(engine, expire_on_commit=False, autoflush=False) as db:
        roles = {"1": ["产品"], "2": ["研发负责人"], "3": ["后端"], "4": ["UI"],
                 "5": ["测试"], "6": ["发版"], "7": ["前端B"]}
        project = Project(id=1, title="售后", product="票务",
                          settings=dict(roles=roles, pm=1, lead=2, release=6))
        db.add_all([User(id=int(uid), username="worker" + uid, role="member", password_hash="!") for uid in roles])
        db.add_all([project, Project(id=2, title="其他", product="票务", settings={})])
        db.flush()

        def setrow(eid, kind=None, pid=1, **fields):
            if kind:
                db.add(Entry(id=eid, project_id=pid, kind=kind, fields=fields))
            else:
                row = db.get(Entry, eid)
                row.fields = {**row.fields, **fields}
            db.flush()

        setrow(10, "versions", title="V3.2", status="计划中", date="2027-02-03")
        setrow(11, "iterations", title="售后一期", status="进行中", version_id=10, end="2027-02-02")
        setrow(12, "stories", title="退款", status="开发中", iteration_id=11, assignee=2, ui=True, prd="不可回显")
        setrow(13, "stories", pid=2, title="其他项目需求", status="开发中", iteration_id=11)
        for i, role, who in [(20, "后端", 3), (21, "前端B", 7), (22, "UI", 4), (23, "测试", 5), (24, "产品验收", 1)]:
            setrow(i, "tasks", type=role, status="未开始", title=f"退款{role}", story_id=12,
                   assignee=who, end="2027-01-31", spent=0)
        db.commit()

        def current(kind="stories", eid=12):
            result = plan(db, project, kind, eid)
            assert "其他项目需求" not in str(result) and "不可回显" not in str(result)
            assert not db.dirty and not db.new and not db.deleted
            assert len({s["key"] for s in result["steps"]}) == len(result["steps"])
            return result

        yield current, setrow, project


def test_parallel_development_design_and_gated_acceptance(team):
    get, change, _ = team
    assert [(s["id"], s["owner_id"], s["ops"]) for s in get()["steps"]] == [
        (20, 3, ["task_log"]), (21, 7, ["task_log"]), (22, 4, ["task_log"])]
    change(20, status="进行中")
    change(21, status="已完成")
    change(22, status="待设计确认")
    assert get()["steps"] == [
        dict(key="task:20", kind="tasks", id=20, title="退款后端", role="后端", task_type="后端",
             owner_id=3, due="2027-01-31", ops=["task_log", "task_finish"]),
        dict(key="confirm:22", kind="tasks", id=22, title="确认设计 · 退款UI", role="产品",
             owner_id=1, due="2027-01-31", ops=[])]
    change(20, status="已完成")
    change(22, status="已完成")
    change(12, status="测试可启动")
    assert [s["id"] for s in get()["steps"]] == [23]
    change(12, status="测试中")
    change(23, status="进行中")
    assert get()["steps"][0]["ops"] == ["task_log", "task_finish"]
    change(23, status="已完成")
    change(12, status="测试完毕")
    change(24, status="进行中")
    assert [(s["id"], s["owner_id"], s["ops"]) for s in get()["steps"]] == [(24, 1, ["task_log", "task_finish"])]
    assert get()["steps"][0]["task_type"] == "产品验收"
    change(24, status="已完成")
    change(12, status="已验收")
    assert get() == dict(title="退款", complete=True, steps=[], issues=[])


def test_version_handoffs_require_release_gates(team):
    get, change, _ = team

    def version():
        return get("versions", 10)

    change(11, status="未开始", start="2027-01-30")
    assert [(s["kind"], s["id"], s["ops"]) for s in version()["steps"]] == [("iterations", 11, [])]
    change(11, status="进行中")
    assert [s["id"] for s in version()["steps"]] == [20, 21, 22]
    change(12, status="已验收")
    assert not any(s["id"] == 11 for s in version()["steps"])
    for tid in range(20, 25):
        change(tid, status="已完成")
    assert [(s["id"], s["owner_id"], s["ops"]) for s in version()["steps"]] == [(11, 2, [])]
    change(11, status="已完成")
    assert [(s["id"], s["owner_id"], s["ops"]) for s in version()["steps"]] == [(10, 6, [])]
    change(12, plan_id=999991)
    result = version()
    assert not any(s["id"] == 10 for s in result["steps"])
    assert "测试计划" in str(result["issues"]) and "999991" not in str(result)
    change(10, status="已发布")
    assert version()["complete"] and not version()["steps"]


def test_defect_and_plan_block_finish_even_if_follow_up_suppressed(team):
    get, change, _ = team
    for tid in (20, 21, 22):
        change(tid, status="已完成")
    change(12, status="测试中")
    change(23, status="进行中")
    change(30, "bugs", category="迭代", status="待修复", story_id=12, title="金额", assignee=3, fixer=3)
    change(31, "bugs", category="非生产", status="待修复", story_id=12, title="预览", assignee=3)
    assert {s["id"]: s["ops"] for s in get()["steps"]} == {23: ["task_log"], 30: []}
    change(30, status="待测试", assignee=5, qa=5)
    assert next(s for s in get()["steps"] if s["id"] == 30)["owner_id"] == 5
    change(30, dispatch_mark="不再跟")
    assert [(s["id"], s["ops"]) for s in get()["steps"]] == [(23, ["task_log"])]
    change(30, status="已关闭")
    change(23, tracking_plan_id=999999)
    assert get()["steps"][0]["ops"] == ["task_log"] and "999999" not in str(get())
    change(23, tracking_plan_id=0)
    assert "task_finish" in get()["steps"][0]["ops"]


def test_never_guess_or_chase_invalid_owners(team):
    get, change, p = team
    change(20, assignee=4)
    change(21, dispatch_mark="暂不做")
    change(22, assignee=98)
    assert get()["issues"] and not get()["steps"]
    change(22, assignee=4)
    del p.settings["roles"]["4"]
    assert not get()["steps"]
    p.settings["project_status"] = "已关闭"
    change(20, assignee=3)
    assert not get()["steps"]


def test_design_reviews_and_scheduling(team):
    get, change, _ = team
    for status, owner in (("草稿", 1), ("待产品评审", 2), ("产品退回", 1), ("待技术设计", 2),
                          ("技术退回", 3), ("待技术评审", 2)):
        change(12, status=status, assignee=owner)
        assert [(s["id"], s["owner_id"], s["ops"]) for s in get()["steps"]] == [(12, owner, [])]
    change(12, status="待拆分", iteration_id=0)
    assert [(s["id"], s["owner_id"]) for s in get()["steps"]] == [(12, 1)]
    change(12, iteration_id=11)
    for i in range(20, 25):
        change(i, story_id=13)
    assert [(s["id"], s["owner_id"]) for s in get()["steps"]] == [(12, 2)]
    assert "测试" in str(get()["issues"]) and "UI" in str(get()["issues"])


def test_unknown_target_or_kind_and_old_data(team):
    get, change, _ = team
    for kind, eid in [("stories", 13), ("stories", 10), ("tasks", 20), ("versions", 999999)]:
        with pytest.raises(HTTPException):
            get(kind, eid)
    change(20, title="", end="not-a-date")
    step = get()["steps"][0]
    assert step["title"] and step["due"] == ""
    change(12, status="")
    assert not get()["steps"] and get()["issues"]


def test_real_ledger_rework_then_release(project, qa_in_progress, engine):
    """Drive the original HTTP commands, re-opening snapshots between role handoffs."""
    ids, post, snapshot = project
    story, dev, qa, acceptance = qa_in_progress
    current = snapshot()
    version = current["versions"][0]
    sprint = current["iterations"][0]

    def check(key, person):
        with Session(engine) as session:
            row = session.query(Project).one()
            result = plan(session, row, "versions", version["id"])
            if key:
                assert not result["issues"]
                assert [(step["key"], step["owner_id"]) for step in result["steps"]] == [(key, ids[person])]
            else:
                assert result["complete"] and not result["steps"]

    check(f'task:{qa["id"]}', "qa2")
    post("qa2", "task_finish", qa, result="已回归")
    check(f'task:{acceptance["id"]}', "pm")
    post("pm", "task_return", acceptance, task_id=dev["id"], note="补充退款凭证")
    check(f'task:{dev["id"]}', "dev")
    for row, who in [(dev, "dev"), (qa, "qa2"), (acceptance, "pm")]:
        check(f'task:{row["id"]}', who)
        post(who, "task_log", row, hours=1, remaining=0, note="已核对")
        post(who, "task_finish", row, result="按验收要求处理完成")
    check(f'finish:{sprint["id"]}', "lead")
    post("lead", "iteration_finish", sprint, note="复盘完毕")
    check(f'release:{version["id"]}', "release")
    risk = snapshot()["patrol"]["projects"][0]["versions"][0]
    post("release", "version_release", version, note="已发布", confirm_release=True,
         evidence_token=risk["evidence_token"], exception_reason="历史演练未登记明细，发布前人工复查")
    check(None, None)


def test_shared_accounts_and_incomplete_historical_records_are_not_executable(team):
    get, change, p = team
    p.settings["shared"] = 3
    p.settings["roles"]["3"].append("公共账号")
    change(21, spent=None)
    change(22, status="已完成")
    assert not any(s["ops"] for s in get()["steps"])
    assert get()["issues"]


def test_version_coordinates_two_sprints_without_duplicate_handoffs(team):
    get, change, _ = team
    change(11, status="未开始")
    change(40, "stories", title="另一需求", status="待拆分", iteration_id=11)
    change(41, "iterations", status="进行中", version_id=10)
    change(42, "stories", title="评审需求", status="待技术评审", assignee=2, iteration_id=41)
    assert [s["id"] for s in get("versions", 10)["steps"]] == [11, 42]


def test_multiple_flows_share_one_snapshot_with_independent_results(team, engine):
    from sqlalchemy import event
    from app.services.collaboration_rules import plan_many
    get, change, p = team
    change(43, "stories", title="排期", status="待拆分", iteration_id=0)
    statements = []

    def observe(conn, cursor, statement, *args):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", observe)
    try:
        results = plan_many(object_session(p), p, [("stories", 43), ("versions", 10), ("stories", 12), ("stories", 13)])
    finally:
        event.remove(engine, "before_cursor_execute", observe)
    assert sum("FROM rd_entries" in sql for sql in statements) == 1
    assert all("password_hash" not in sql for sql in statements)
    assert set(results) == {("stories", 43), ("versions", 10), ("stories", 12)}
    for target, result in results.items():
        assert result == get(*target)
