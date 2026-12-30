"""Local fixtures for read-only delivery conversations, never production data."""
from datetime import datetime

import pytest
from sqlalchemy.orm import Session

from app.models import User
from app.services import delivery_patrol
from app.services.delivery import Entry, Project
from test_delivery_bugs import engine


@pytest.fixture
def desk(engine, monkeypatch):
    monkeypatch.setattr(delivery_patrol, "now", lambda: datetime(2027, 1, 1, 23, 59))
    with Session(engine, autoflush=False, expire_on_commit=False) as db:
        user = User(id=1, username="tester", display_name="小张", role="member", password_hash="!")
        peer = User(id=2, username="peer", display_name="小李", role="member", password_hash="!")
        team = dict(roles={"1":["产品","发版"], "2":["研发负责人"]}, pm=1, lead=2, release=1)
        db.add_all([user, peer, Project(id=1, title="票务团队", product="票务", settings=team),
                    Project(id=2, title="财务团队", product="财务", settings=dict(team, roles={"2":["产品"]}))])
        db.flush()

        def add(kind, eid, title, status, pid=1, **fields):
            db.add(Entry(id=eid, kind=kind, project_id=pid, fields=dict(title=title, status=status, **fields)))

        add("versions", 1, "V1.0", "计划中", date="2027-01-07")
        add("versions", 2, "V1.01", "计划中", date="2027-01-08")
        add("versions", 3, "V2.0", "计划中", date="2026-12-26")
        add("versions", 4, "V1.0", "计划中", pid=2, date="2027-01-01")
        add("versions", 5, "V9.0", "已发布", date="2026-12-30", done_at="2026-12-31T10:00:00")
        add("iterations", 6, "跨年", "进行中", version_id=1)
        add("iterations", 7, "元旦", "已完成", version_id=5)
        add("requests", 10, "退票改签", "已拆分", reporter=1)
        add("requests", 11, "退票审批", "已拆分", reporter=2)
        add("requests", 12, "退票限制", "待评估", assignee=1, expected_date="2027-01-02")
        add("stories", 20, "改签审批", "开发中", iteration_id=6, request_id=11,
            linked_request_ids=[10], assignee=2, plan_id=1234567, prd="禁止回显原文")
        add("stories", 21, "退款入账", "已发布", iteration_id=7, request_id=11)
        add("stories", 22, "私有需求", "开发中", pid=2, assignee=1)
        add("tasks", 30, "退款核算", "已完成", story_id=20, type="后端", assignee=2)
        add("tasks", 31, "审核交互", "进行中", story_id=20, type="UI", assignee=1, end="2026-12-31")
        add("tasks", 32, "测试尚未就绪", "未开始", story_id=20, type="测试", assignee=1)
        add("bugs", 40, "路由错误", "待修复", story_id=20, category="迭代", severity="致命", assignee=2, reporter=1, reopens=2)
        add("bugs", 41, "导出错误", "待测试", assignee=1, qa=1, creator=1, severity="严重")
        add("bugs", 42, "历史缺陷", "已关闭", fixer=1)
        add("bugs", 43, "其他人的", "待修复", assignee=2)
        add("bugs", 44, "私有缺陷", "待修复", pid=2, assignee=1)
        add("tickets", 50, "客户工单", "待处理", assignee=1)
        db.commit()

        def ask(intent, question, context=None):
            from app.services.desk_delivery import answer
            result = answer(db, user, intent, question, context or {})
            assert "禁止回显原文" not in str(result) and "1234567" not in str(result)
            assert not db.new and not db.dirty and not db.deleted
            return result

        yield ask, db


def ids(r):
    return {item["id"] for item in r["items"]}


def test_my_progress_and_linked_request(desk):
    ask, db = desk
    assert ids(ask("progress", "我的需求什么时候能上线？")) == {12, 20}
    row = ask("progress", "看看用户需求 #10 的进展")
    assert ids(row) == {20} and row["context"]["id"] == 20
    detail = row["items"][0]["detail"]
    assert "1/3" in detail and "目标" in detail and "2027-01-07" in detail and "1" in detail
    assert "小张" in str(ask("progress", "卡在谁手里？", row["context"]))
    assert "2026-12-31" in str(ask("progress", "退款入账什么时候上线？"))
    assert "未排" in str(ask("progress", "需求 #12 何时上线"))
    assert not ask("progress", "#777 需求进度")["items"]


def test_risk_and_readiness(desk):
    ask, _ = desk
    release = ask("release", "近一周发版风险")
    assert ids(release) == {1}
    assert ids(ask("release", "过去一周呢？", release["context"])) == {3}
    result = ask("readiness", "V1.0 能上线吗")
    assert ids(result) == {1}
    for term in ("受阻", "迭代 Bug 未关闭", "关联计划未通过校验", "1/3"):
        assert term in str(result)
    assert ids(ask("readiness", "V1.01 能发布吗", result["context"])) == {2}
    assert not ask("readiness", "V1.02 能上线吗")["items"]


def test_related_and_todos(desk):
    ask, _ = desk
    result = ask("bugs", "和我相关的bug")
    assert ids(result) == {40, 41, 42} and result["total"] == 3
    assert ids(ask("bugs", "待我验证", result["context"])) == {41}
    assert ids(ask("bugs", "我提出的", result["context"])) == {40, 41}
    assert ids(ask("bugs", "只看未关闭", result["context"])) == {40, 41}
    assert ids(ask("bugs", "重开", result["context"])) == {40}
    assert ids(ask("today", "今天我有哪些工作？")) == {12, 31, 41, 50}


def test_untrusted_context_and_revoked_access(desk):
    ask, db = desk
    for intent, kind, eid in [("bugs", "bugs", 44), ("readiness", "versions", 4), ("progress", "stories", 22)]:
        assert not ask(intent, "只看这个", dict(project_id=2, id=eid, kind=kind))["items"]
        assert not ask(intent, f"#{eid}")["items"]
    previous = ask("progress", "#20")["context"]
    db.get(Project, 1).settings = dict(roles={"2":["产品"]})
    db.commit()
    assert not ask("progress", "还剩哪些任务", previous)["items"]


def test_context_rollover_and_external_id(desk):
    ask, _ = desk
    assert ids(ask("progress", "20")) == {20}
    assert not ask("progress", "查禅道 #20 进展")["items"]
    assert not ask("progress", "https://test.chandao.net/story-view-20.html 的进度")["items"]
    assert not ask("bugs", "https://test.chandao.net/bug-view-41.html 状态")["items"]
    focus = ask("bugs", "请问哪些待我验证")["context"]
    assert ids(ask("bugs", "我提出的", focus)) == {40, 41}
    assert ids(ask("bugs", "待我处理", focus)) == {41}
    focus = ask("progress", "#20")["context"]
    assert ids(ask("progress", "我的需求什么时候上线", focus)) == {12, 20}
    result = ask("progress", "哪些任务没完成？", focus)
    assert "审核交互" in str(result) and "退款核算" not in str(result)


def test_calendar_and_release_scope(desk):
    ask, _ = desk
    release = ask("release", "近一周发版情况")
    upcoming = ask("release", "下周呢？", release["context"])
    assert ids(upcoming) == {1, 2}
    assert "2027-01-04 至 2027-01-10" in upcoming["answer"]
    assert ids(ask("release", "上周呢？", upcoming["context"])) == {3}
    assert not ask("release", "本周还有哪些", release["context"])["items"]
    assert "2026-12-26 至 2027-01-01" in ask("release", "过去一周")["answer"]
    assert not ask("release", "2026-10-11 的发布风险")["items"]
    assert not ask("release", "未来 90 天发版风险")["items"]
    assert "审核交互" in str(ask("readiness", "哪些任务未完成？", release["context"]))


def test_mine_permissions_and_named_version(desk):
    ask, db = desk
    second = db.get(Project, 2)
    second.settings = dict(roles={"1": ["产品"]})
    db.commit()
    assert ids(ask("readiness", "V1.0 能发版吗")) == {1, 4}
    assert ids(ask("readiness", "票务团队 V1.0 能发版吗")) == {1}
    assert ids(ask("readiness", "这个版本呢？", dict(kind="versions", id=1, project_id=1))) == {1}
    assert ids(ask("readiness", "这个版本呢？", dict(kind="versions", id=4, project_id=1))) == set()
    assert ids(ask("bugs", "我相关的 Bug", dict(project_id=1))) == {40, 41, 42}


def test_iteration_evidence_and_todo_subsets(desk):
    ask, _ = desk
    assert "跨年" in ask("release", "近一周发版的迭代风险和任务完成情况")["items"][0]["detail"]
    assert ids(ask("today", "今天的 UI 任务")) == {31}
    assert ids(ask("today", "逾期的呢")) == {31}
    assert not ask("today", "我今天有哪些开发任务？")["items"]
    assert "的的" not in ask("bugs", "我提出的")["answer"]


def test_today_drilldown(desk):
    ask, _ = desk
    scope = {"kind": "tasks", "id": 31, "project_id": 1}
    assert ids(ask("today", "这个任务的详情", scope)) == {31}
    assert ids(ask("today", "所有待办", scope)) == {12, 31, 41, 50}
    assert not ask("today", "查看 #777 的详情")["items"]


def test_legacy_entry_without_title_or_status_is_still_counted(desk):
    ask, db = desk
    db.add(Entry(id=91, kind="bugs", project_id=1, fields={"assignee": 1}))
    db.commit()
    result = ask("bugs", "我的 Bug")
    assert 91 in ids(result) and "未命名" in str(result) and "状态待核对" in str(result)


def test_inbox_only_my_open_work_without_chat_limit(desk):
    from app.services import desk_delivery
    _, db = desk
    me = db.get(User, 1)
    me.role = "admin"
    db.add_all(Entry(id=i, kind="tickets", project_id=1, fields=dict(
        title=f"工单{i}", status="待处理", assignee=1, description="保密")) for i in range(60, 82))
    db.commit()
    items = desk_delivery.inbox(db, me)
    assert {r["target_id"] for r in items} == {12, 31, 41, 50, *range(60, 82)}
    assert len(items) == len({r["key"] for r in items}) == 26
    assert items[0]["key"] == "delivery:1:tasks:31"
    assert "审核交互" in items[0]["title"] and "逾期" in items[0]["summary"]
    assert all(r["kind"] == "delivery" and r["project_id"] == 1 and r["action"] for r in items)
    assert all(term not in str(items) for term in ("保密", "禁止回显原文", "1234567"))
    assert not db.new and not db.dirty and not db.deleted
    project = db.get(Project, 1)
    project.settings = dict(project.settings, project_status="已关闭")
    db.commit()
    assert desk_delivery.inbox(db, me) == []


def test_inbox_review_handoffs_acceptance_and_role_gates(desk):
    from app.services import desk_delivery
    _, db = desk
    def add(kind, eid, stage, owner, **fields):
        db.add(Entry(id=eid, kind=kind, project_id=1, fields=dict(
            title=f"交接{eid}", status=stage, assignee=owner, **fields)))

    add("requests", 60, "待认领", 3)
    add("requests", 61, "已通过", 1)
    add("stories", 62, "待产品评审", 2)
    add("stories", 63, "待技术评审", 2)
    add("stories", 64, "待拆分", 2, iteration_id=0)
    add("tasks", 65, "待设计确认", 2, story_id=20, type="UI")
    add("tasks", 66, "未开始", 1, story_id=20, type="产品验收")
    add("bugs", 67, "待项目验证", 3, reporter=1, source="项目组")
    add("tickets", 68, "已解决", 1)
    add("iterations", 69, "未开始", 2)
    add("stories", 70, "草稿", 1, iteration_id=69)
    add("tasks", 71, "未开始", 1, story_id=70, type="UI")
    db.commit()

    def items(uid):
        return {i["target_id"]: i for i in desk_delivery.inbox(db, db.get(User, uid))}
    assert set(items(1)) == {12, 31, 41, 50, 60, 61, 64, 65, 70}
    assert set(items(2)) == {40, 43, 62, 63, 69}
    assert items(2)[63]["action"] == "去评审"
    assert "待安排迭代" in items(1)[64]["summary"]
    story = db.get(Entry, 20)
    story.fields = dict(story.fields, status="测试完毕")
    db.commit()
    assert 66 not in items(1)
    bug = db.get(Entry, 40)
    bug.fields = dict(bug.fields, status="已关闭")
    db.commit()
    assert items(1)[66]["action"] == "去验收"


def test_inbox_missing_evidence_then_ready_for_manual_release(desk, monkeypatch):
    from app.services import desk_delivery, delivery, delivery_evidence
    _, db = desk
    team = db.get(Project, 1)
    team.settings = dict(team.settings, roles={"1": ["产品", "发版", "测试"], "2": ["研发负责人"]})
    def change(eid, **fields):
        row = db.get(Entry, eid)
        row.fields = dict(row.fields, **fields)
    change(20, status="已验收", plan_id=0, criteria="不得出现在待办的验收原文")
    change(31, status="已完成")
    change(32, status="已完成")
    change(40, status="已关闭")
    db.commit()
    me = db.get(User, 1)
    def items(uid=1):
        return {i["target_id"]: i for i in desk_delivery.inbox(db, db.get(User, uid))}
    monkeypatch.setattr(delivery, "can_qa", lambda db, user: False)
    assert 20 not in items()
    assert "待完成迭代" in items(2)[6]["summary"]
    monkeypatch.setattr(delivery, "can_qa", lambda db, user: True)
    result = items()
    assert result[20]["evidence"] and result[20]["action"] == "去补证"
    assert "验收原文" not in str(result) and 1 not in result
    change(20, review_round_id=999)
    db.commit()
    assert 20 not in items()
    change(20, review_round_id=0)
    change(6, status="已完成")
    db.commit()
    assert 1 not in items()
    story = dict(db.get(Entry, 20).fields, id=20)
    task = dict(db.get(Entry, 32).fields, id=32)
    baseline = delivery_evidence.evaluate(db, [story], [task])[20]["baseline"]
    db.add(delivery_evidence.Proof(project_id=1, story_id=20, round_id=0, ordinal=1,
        criterion=story["criteria"], baseline=baseline, task_id=32, plan_id=0, case_id=0,
        case_revision=0, execution_id=0, actor_id=me.id, recorded_at="2027-01-01",
        reference="人工核对", result="确认通过"))
    db.commit()
    result = items()
    assert 20 not in result and result[1]["action"] == "去核对发布"
    assert db.get(Entry, 1).fields["status"] == "计划中"
    change(20, criteria="验收变更")
    db.commit()
    result = items()
    assert 1 not in result and "失效" in result[20]["summary"]


def test_inbox_recheck_invalid_bound_plan_only_for_original_tester(desk, monkeypatch):
    from app.models import Library, TestCase, TestPlan, TestPlanCase
    from app.services import delivery, desk_delivery
    _, db = desk
    team = db.get(Project, 1)
    team.settings = dict(team.settings, roles={"1": ["测试"], "2": ["测试", "研发负责人"]})
    story = db.get(Entry, 20)
    story.fields = dict(story.fields, status="已验收", plan_id=88, criteria="退款成功")
    for eid in (31, 32):
        task = db.get(Entry, eid)
        task.fields = dict(task.fields, status="已完成")
    bug = db.get(Entry, 40)
    bug.fields = dict(bug.fields, status="已关闭")
    db.add(Library(id=7, name="退款产品"))
    db.flush()
    db.add_all([TestCase(id=75, library_id=7, title="当前正式用例"),
                TestPlan(id=88, library_id=7, name="受限的正式计划")])
    db.flush()
    member = TestPlanCase(plan_id=88, case_id=75, exec_status="failed")
    db.add(member)
    db.commit()

    def checks(uid):
        return [i for i in desk_delivery.inbox(db, db.get(User, uid)) if i.get("retest_plan_id")]
    monkeypatch.setattr(delivery, "can_qa", lambda db, user: True)
    assert not checks(2)
    [item] = checks(1)
    assert item["target_kind"] == "tasks" and item["target_id"] == 32
    assert item["retest_plan_id"] == 88 and item["retest_library_id"] == 7
    assert item["action"] == "去复核" and "受限的正式计划" not in str(item)
    from app.services import home_inbox
    monkeypatch.setattr(home_inbox.qa_inbox, 'inbox', lambda *_: [
        dict(kind="plan", target_id=88, summary="1 条阻塞待处理", assignee="tester", exec_status="")])
    combined = home_inbox.collect(db, db.get(User, 1), 7, can_qa=True)
    [merged] = [c for c in combined if c["kind"] == "plan" or c.get("retest_plan_id")]
    assert "正式测试计划" in merged["summary"] and "阻塞" in merged["summary"]
    assert not merged["assignee"] and not merged["exec_status"]
    assert len([i for i in desk_delivery.inbox(db, db.get(User, 1)) if i.get("evidence")]) == 1
    monkeypatch.setattr(delivery, "can_qa", lambda db, user: False)
    assert not checks(1)
    monkeypatch.setattr(delivery, "can_qa", lambda db, user: True)
    member.exec_status = "passed"
    db.commit()
    assert not checks(1)
    story.fields = dict(story.fields, plan_id=999)
    db.commit()
    assert not checks(1)  # A deleted plan cannot be opened.
