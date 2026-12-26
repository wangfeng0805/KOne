"""Cross-team figures and the virtual employee's assessment of a single workspace."""
from copy import deepcopy
from datetime import date, timedelta
import json

import pytest

from app.services.delivery_risk import assess
from test_core import client
from test_delivery import Project


TODAY = date(2027, 1, 1)
PROJECT = dict(id=10, product="订单", title="日常研发")


def day(n):
    return (TODAY + timedelta(days=n)).isoformat()


@pytest.fixture
def ready():
    return dict(
        versions=[dict(id=1, title="V1", date=day(7), status="计划中")],
        iterations=[dict(id=2, version_id=1, end=day(-1), status="已完成")],
        stories=[dict(id=3, iteration_id=2, status="已验收")],
        tasks=[dict(id=4, type="测试", story_id=3, status="已完成", end=day(-1),
                    estimate=1.2, spent=1.1, remaining=0)],
        bugs=[dict(id=5, story_id=3, category="迭代", status="已关闭", severity="严重")],
    )


def assess_one(data, plans=None):
    return assess(PROJECT, data, plans or {}, TODAY)["versions"][0]


def issues(version):
    return {r["code"]: (r["bad"], r["kind"], r["ids"]) for r in version["issues"]}


def test_empty_workspace_has_zero_metrics():
    report = assess(PROJECT, {}, {}, TODAY)
    assert not report["versions"]
    assert report["metrics"] and not any(report["metrics"].values())


def test_totals_include_all_activity_but_rollup_only_follows_current_scope(ready):
    ready["versions"].append(dict(id=11, title="V0", date=day(-1), status="已发布"))
    ready["iterations"].append(dict(id=12, version_id=11, end=day(-2), status="已完成"))
    ready["stories"].extend([dict(id=13, iteration_id=12, status="已发布"),
                             dict(id=16, iteration_id=0, status="待拆分")])
    ready["tasks"].extend([dict(id=14, story_id=13, type="后端", status="已完成",
                                estimate=0.1, spent=3.01, remaining=0.9),
                           dict(id=17, story_id=16, type="测试", status="未开始", end=day(0),
                                estimate=0.4, spent=0, remaining=0.4)])
    ready["bugs"].extend([dict(id=15, story_id=3, category="线上生产", status="待修复", severity="致命"),
                          dict(id=18, story_id=0, category="非生产", status="待测试", severity="严重"),
                          dict(id=19, story_id=16, category="迭代", status="待修复", severity="一般", version_id=1)])
    saved = deepcopy(ready)
    result = assess(PROJECT, ready, {}, TODAY)
    assert result["metrics"] == dict(stories=3, accepted=2, tasks=3, done=2, estimate=1.7, spent=4.11,
                                     remaining=0.4, late_tasks=0, iterations=2, late_iterations=0,
                                     bugs=3, critical=2, testing=1)
    assert result["versions"] == [dict(id=1, title="V1", date=day(7), days=7, level="就绪", stories=1,
                                      accepted=1, iterations=1, tasks=1, done=1, bugs=0, issues=[])]
    assert ready == saved


def test_empty_scope_is_never_ready(ready):
    ready["iterations"][0]["version_id"] = 0
    assert issues(assess_one(ready)) == {"no_iteration": (True, "versions", [1])}
    ready["iterations"][0]["version_id"] = 1
    ready["stories"][0]["iteration_id"] = 0
    assert issues(assess_one(ready)) == {"no_story": (True, "versions", [1])}


def test_each_blocker_links_to_actual_record_and_warnings_do_not_mask_it(ready):
    ready["versions"][0].update(date=day(0))
    ready["iterations"][0].update(status="进行中")
    ready["stories"][0].update(status="测试中")
    ready["tasks"][0].update(status="进行中", tracking_plan_id=7171)
    ready["bugs"][0].update(status="待修复")
    ready["bugs"].append(dict(id=6, story_id=3, category="迭代", status="待测试", version_id=99))
    result = assess(PROJECT, ready, {}, TODAY)
    assert result["metrics"]["late_tasks"] == result["metrics"]["late_iterations"] == 1
    version = result["versions"][0]
    assert version["level"] == "受阻" and version["bugs"] == 2 and not version["accepted"]
    assert issues(version) == {
        "iteration_open": (True, "iterations", [2]),
        "story_pending": (True, "stories", [3]),
        "task_open": (True, "tasks", [4]),
        "bug_open": (True, "bugs", [5, 6]),
        "tracking_failed": (False, "tasks", [4]),
        "iteration_late": (False, "iterations", [2]),
        "task_late": (False, "tasks", [4]),
        "due_soon": (False, "versions", [1]),
    }
    assert all(r["advice"] and r["title"] for r in version["issues"])
    assert "7171" not in json.dumps(result)


@pytest.mark.parametrize(("days", "code"), [(-2, "past_due"), (0, "due_soon"), (3, "due_soon"), (4, None)])
def test_beijing_calendar_warnings_are_not_gates(ready, days, code):
    ready["versions"][0].update(date=day(days))
    v = assess_one(ready)
    assert v["days"] == days
    assert v["level"] == ("关注" if code else "就绪")
    assert issues(v) == ({code: (False, "versions", [1])} if code else {})


@pytest.mark.parametrize("counts", [None, (0, 0), (2, 1), (1, 1)])
def test_shared_plan_must_be_live_nonempty_and_all_passed_with_no_details_disclosed(ready, counts):
    ready["stories"][0].update(plan_id=7171)
    ready["stories"].append(dict(id=8, iteration_id=2, status="已验收", plan_id=7171))
    plans = {} if not counts else {7171: dict(id=7171, title="Private", total=counts[0], passed=counts[1])}
    v = assess_one(ready, plans)
    if counts == (1, 1):
        assert v["level"] == "就绪" and not v["issues"]
    else:
        assert v["level"] == "受阻"
        assert issues(v) == {"plan_failed": (True, "stories", [3, 8])}
    text = json.dumps(v)
    assert "7171" not in text and "Private" not in text


def test_same_title_never_merges_teams_or_changes_source(ready):
    project_b = dict(PROJECT, id=20, title="客户交付")
    data_b = deepcopy(ready)
    data_b["versions"][0].update(id=101)
    data_b["iterations"][0].update(version_id=101, status="进行中", end=day(0))
    data_b["tasks"][0].update(status="未开始", end=day(0))
    a = assess_one(ready)
    b = assess(project_b, data_b, {}, TODAY)
    assert a["level"] == "就绪"
    assert b["versions"][0]["level"] == "受阻"
    assert b["metrics"]["late_iterations"] == b["metrics"]["late_tasks"] == 0
    assert b["versions"][0]["id"] == 101 and b["versions"][0]["title"] == a["title"]


def test_same_name_teams_and_removed_links_do_not_cross_reference(ready):
    # Multiple projects can release the same named version on the same day.
    ready["versions"].append(dict(id=51, project_id=20, title="V1", date=day(-1), status="计划中"))
    ready["versions"].append(dict(id=52, title="V2", date=day(5), status="计划中"))
    ready["iterations"].append(dict(id=53, version_id=52, status="进行中", end=day(0)))
    ready["stories"].append(dict(id=54, iteration_id=53, status="测试中"))
    ready["bugs"].append(dict(id=55, category="迭代", story_id=54, version_id=1, status="待修复"))
    versions = assess(PROJECT, ready, {}, TODAY)["versions"]
    assert [(v["id"], v["level"]) for v in versions] == [(52, "受阻"), (1, "就绪")]
    assert issues(versions[0])["bug_open"] == (True, "bugs", [55])


def test_assessment_matches_real_release_and_cannot_publish_on_actors_behalf(client):
    p = Project(client, "risk_owner")
    p.ready()
    dev = p.task("后端")["id"]
    qa = p.task("测试", p.qa)["id"]
    acceptance = p.data()["tasks"][-1]["id"]

    def risk():
        d = p.data()
        return assess(d["project"], d, {}, date(2027, 4, 28))["versions"]

    assert risk()[0]["level"] == "受阻"
    p.call("version_release", p.v, note="未验收", status=422)
    p.finish(dev)
    p.finish(qa, True)
    p.finish(acceptance)
    assert issues(risk()[0]) == {"iteration_open": (True, "iterations", [p.it]),
                                 "due_soon": (False, "versions", [p.v]),
                                 "iteration_late": (False, "iterations", [p.it])}
    p.call("iteration_finish", p.it, note="复盘完成")
    assert risk()[0]["level"] == "关注"
    p.call("version_release", p.v, headers=p.qa_headers, note="尝试代发", status=403)
    p.call("version_release", p.v, note="发版人确认")
    assert risk() == []
