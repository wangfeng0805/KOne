"""QA plan linkage across rework, acceptance, sprint completion and release.

The delivery HTTP fixture supplies a fresh SQLite schema per test. The existing
test plan and its executions are database records, not a mock of check_plan().
"""
from sqlalchemy.orm import Session

from app.models import Library, Profile, TestCase, TestPlan, TestPlanCase
from test_delivery_bugs import build_ready_story, engine, project, tested_sr


def exception(snapshot):
    risk = snapshot()['patrol']['projects'][0]['versions'][0]
    return dict(confirm_release=True, evidence_token=risk['evidence_token'], exception_reason='历史演练未登记明细，上线前人工复查')


def test_plan_binding_access_and_recheck_against_live_results(engine, project, tested_sr):
    ids, post, snapshot = project
    _, dev, qa, acceptance = tested_sr
    with Session(engine, expire_on_commit=False) as db:
        profile = Profile(user_id=ids["qa2"], jobs=["PM"])
        lib = Library(name="测试库")
        db.add_all([profile, lib])
        db.flush()
        plan = TestPlan(name="防重回归", library_id=lib.id)
        case = TestCase(title="连续点击", library_id=lib.id)
        alternate = TestPlan(name="另一份已通过的计划", library_id=lib.id)
        db.add_all([plan, case, alternate])
        db.flush()
        item = TestPlanCase(plan_id=plan.id, case_id=case.id, exec_status="passed")
        db.add_all([item, TestPlanCase(plan_id=alternate.id, case_id=case.id, exec_status="passed")])
        db.commit()
        # A project tester needs platform QA access before seeing or binding a plan.
        post("qa2", "task_finish", qa, result="通过", plan_id=plan.id, denied=True)
        profile.jobs, item.exec_status = ["QA"], "failed"
        db.commit()
        post("qa2", "task_finish", qa, result="通过", plan_id=plan.id, denied=True)
        item.exec_status = "passed"
        db.commit()
        post("qa2", "task_finish", qa, result="通过", plan_id=plan.id)
        assert snapshot()["stories"][0]["plan_id"] == plan.id
        post("pm", "task_log", acceptance, hours=1, remaining=0, note="已核对")
        item.exec_status = "failed"
        db.commit()
        post("pm", "task_finish", acceptance, result="忽略计划变化", denied=True)
        post("pm", "task_return", acceptance, task_id=dev["id"], note="回归失败")
        post("dev", "task_log", dev, hours=1, remaining=0, note="修正")
        post("dev", "task_finish", dev, result="已修正")
        post("qa2", "task_log", qa, hours=1, remaining=0, note="回归")
        post("qa2", "task_finish", qa, result="尝试解绑", plan_id=0, denied=True)
        post("qa2", "task_finish", qa, result="尝试换绑", plan_id=alternate.id, denied=True)
        post("qa2", "task_finish", qa, result="仍未通过", denied=True)
        assert snapshot()["stories"][0]["plan_id"] == plan.id
        item.exec_status = "passed"
        db.commit()
        post("qa2", "task_finish", qa, result="复测通过")
        assert snapshot()["stories"][0]["status"] == "测试完毕"
        post("pm", "task_log", acceptance, hours=1, remaining=0, note="复核")
        post("pm", "task_finish", acceptance, result="通过")

        sprint = snapshot()["iterations"][0]
        version = snapshot()["versions"][0]
        item.exec_status = "failed"
        db.commit()
        post("pm", "iteration_finish", sprint, note="验收后计划出现失败", denied=True)
        assert snapshot()["iterations"][0]["status"] == "进行中"
        item.exec_status = "passed"
        db.commit()
        post("pm", "iteration_finish", sprint, note="计划已恢复")
        # A plan can regress even after a successful sprint review.
        item.exec_status = "failed"
        db.commit()
        post("release", "version_release", version, note="跳过计划校验", denied=True)
        data = snapshot()
        assert data["versions"][0]["status"] == "计划中"
        assert data["stories"][0]["status"] == "已验收"
        item.exec_status = "passed"
        db.commit()
        post("release", "version_release", version, note="已核对", **exception(snapshot))
        assert snapshot()["versions"][0]["status"] == "已发布"


def test_soft_deleted_cases_match_plan_page_and_empty_cannot_pass(engine, project, tested_sr):
    import pytest
    from fastapi import HTTPException
    from app.services import delivery

    with Session(engine, expire_on_commit=False) as db:
        lib = Library(name="计划统计测试")
        db.add(lib)
        db.flush()
        plan = TestPlan(name="回归", library_id=lib.id)
        removed = TestCase(title="已删除的失败项", library_id=lib.id, status="deleted")
        valid = TestCase(title="保留项", library_id=lib.id)
        db.add_all([plan, removed, valid])
        db.flush()
        db.add_all([TestPlanCase(plan_id=plan.id, case_id=removed.id, exec_status="failed"),
                    TestPlanCase(plan_id=plan.id, case_id=valid.id, exec_status="passed")])
        db.commit()
        row = delivery.plans(db, plan.id)[0]
        assert (row["total"], row["passed"]) == (1, 1)
        delivery.check_plan(db, plan.id)
        valid.status = "deleted"
        db.commit()
        assert delivery.plans(db, plan.id)[0]["total"] == 0
        with pytest.raises(HTTPException, match="至少有一条用例"):
            delivery.check_plan(db, plan.id)


def test_bound_plan_delete_blocked_until_all_linked_stories_released(engine, project, tested_sr):
    import pytest
    from fastapi import HTTPException
    from app.services import test_plans

    ids, post, snapshot = project
    _, _, qa, acceptance = tested_sr
    with Session(engine, expire_on_commit=False) as db:
        lib = Library(name="受保护的计划")
        db.add_all([lib, Profile(user_id=ids["qa2"], jobs=["QA"])])
        db.flush()
        plan = TestPlan(name="随需求发布", library_id=lib.id)
        case = TestCase(title="提交订单", library_id=lib.id)
        db.add_all([plan, case])
        db.flush()
        db.add(TestPlanCase(plan_id=plan.id, case_id=case.id, exec_status="passed"))
        db.commit()
        pid = plan.id
        post("qa2", "task_finish", qa, result="通过", plan_id=pid)
        with pytest.raises(HTTPException) as err:
            test_plans.delete_plan(db, pid, "qa2")
        assert err.value.status_code == 409 and "未发布" in err.value.detail
        db.rollback()
        assert db.get(TestPlan, pid) is not None
        post("pm", "task_log", acceptance, hours=1, remaining=0, note="验收")
        post("pm", "task_finish", acceptance, result="通过")
        post("pm", "iteration_finish", snapshot()["iterations"][0], note="复盘")
        with pytest.raises(HTTPException) as err:
            test_plans.delete_plan(db, pid, "qa2")
        assert err.value.status_code == 409
        db.rollback()
        post("release", "version_release", snapshot()["versions"][0], note="发布完成", **exception(snapshot))
        assert test_plans.delete_plan(db, pid, "qa2") == {"ok": True}
        assert db.get(TestCase, case.id) is not None


def test_early_tracking_is_optional_owned_and_does_not_bypass_completion(engine, project, tested_sr):
    """Tracking an in-flight plan does not certify it, even for its assignee."""
    from app.services import delivery
    ids, post, snapshot = project
    story, dev, qa, acceptance = tested_sr
    with Session(engine, expire_on_commit=False) as db:
        profile = Profile(user_id=ids["qa2"], jobs=["PM"])
        lib = Library(name="跟踪测试库")
        db.add_all([profile, lib, Profile(user_id=ids["pm"], jobs=["PM"])])
        db.flush()
        a = TestPlan(name="回归 A", library_id=lib.id)
        b = TestPlan(name="回归 B", library_id=lib.id, status="completed")
        cases = [TestCase(title=f"用例 {i}", library_id=lib.id) for i in range(6)]
        db.add_all([a, b, *cases])
        db.flush()
        results = [TestPlanCase(plan_id=a.id, case_id=case.id, exec_status=status)
                   for case, status in zip(cases, ["unexecuted", "failed", "blocked", "skipped", "passed", "failed"])]
        cases[-1].status = "deleted"
        db.add_all([*results, TestPlanCase(plan_id=b.id, case_id=cases[0].id, exec_status="passed")])
        db.commit()
        def track(pid, **options):
            return post("qa2", "task_track_plan", qa, plan_id=pid, **options)

        track(a.id, denied=True)
        profile.jobs = ["QA"]
        db.commit()
        post("admin", "task_track_plan", qa, plan_id=a.id, denied=True)
        post("qa2", "task_track_plan", acceptance, plan_id=a.id, denied=True)
        post("qa2", "task_track_plan", qa, denied=True)
        track(99999, denied=True)
        track(b.id)
        assert track(0)["tracking_plan_id"] == 0
        assert track(a.id)["tracking_plan_id"] == a.id
        data = snapshot()
        assert not data["plans"] and not data["can_qa"]
        assert data["stories"][0]["plan_id"] == 0
        assert data["stories"][0]["status"] == "测试中"
        task = next(t for t in data["tasks"] if t["id"] == qa["id"])
        assert "tracking_plan_id" not in task and task["has_tracking_plan"]
        events = [e for e in data["events"] if e["op"] == "task_track_plan"]
        assert len(events) == 3 and all(not e["note"] for e in events)
        p = delivery.plans(db, a.id)[0]
        assert [p[k] for k in ("total", "passed", "failed", "blocked", "skipped", "unexecuted")] == [5,1,1,1,1,1]
        post("qa2", "task_finish", qa, result="跳过检查", denied=True)
        post("qa2", "task_finish", qa, result="清空", plan_id=0, denied=True)
        post("qa2", "task_finish", qa, result="换成 B", plan_id=b.id, denied=True)
        a.status = "archived"
        db.commit()
        track(a.id, denied=True)
        post("qa2", "task_finish", qa, result="已归档", denied=True)
        track(0)
        a.status = "active"
        for r in results[:-1]:
            r.exec_status = "passed"
        db.commit()
        track(a.id)
        done = post("qa2", "task_finish", qa, result="回归通过")
        assert not done.get("tracking_plan_id")
        assert snapshot()["stories"][0]["plan_id"] == a.id
        track(b.id, denied=True)
        post("pm", "task_return", acceptance, task_id=dev["id"], note="退回修改")
        track(0, denied=True)
        track(b.id, denied=True)


def test_tracked_task_requires_qa_on_reassignment(engine, project):
    ids, post, snapshot = project
    _, _, qa, _ = build_ready_story(project)
    with Session(engine, expire_on_commit=False) as db:
        lib = Library(name="任务交接")
        receiver = Profile(user_id=ids["qa"], jobs=["PM"])
        db.add_all([lib, receiver, Profile(user_id=ids["qa2"], jobs=["QA"]),
                    Profile(user_id=ids["lead"], jobs=["研发"])])
        db.flush()
        plan = TestPlan(name="进行中的计划", library_id=lib.id)
        db.add(plan)
        db.commit()
        post("qa2", "task_track_plan", qa, plan_id=plan.id)
        edit = {k: qa[k] for k in ("title", "start", "end", "estimate", "priority", "size")}
        post("lead", "task_edit", qa, assignee=ids["qa"], **edit, denied=True)
        receiver.jobs = ["QA"]
        db.commit()
        changed = post("lead", "task_edit", qa, assignee=ids["qa"], **edit)
        assert changed["has_tracking_plan"] and "tracking_plan_id" not in changed
        assert post("qa", "task_track_plan", qa, plan_id=0)["tracking_plan_id"] == 0
