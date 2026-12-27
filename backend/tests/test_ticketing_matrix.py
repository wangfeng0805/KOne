"""用虚构需求实跑五层审核，任何一层都不能用场景名替代原始依据。"""
from copy import deepcopy

import numpy as np
import pytest

from app.db import SessionLocal
from app.models import GenerationJob
from app.services import business_flows, business_scenarios, change_impact, jobs, point_evaluation, risk_scope
from test_core import client
from test_refinement_api import apply, seed


def point(text, **fields):
    return dict({"point": text, "source": "票务规则.docx · 字符 1–50", "dimension": "主流程",
                 "selected": True, "action": "新增", "case_ids": [], "evidence_ids": []}, **fields)


def matrix(*checks):
    return [dict(check, id=f"T{i:02}", rule_id=f"R{i:02}") for i, check in enumerate(checks, 1)]


@pytest.fixture(autouse=True)
def identical_vectors(monkeypatch):
    # 即便本地向量把所有项判为相同，也不能吞掉字段、阈值或反向预期。
    monkeypatch.setattr(point_evaluation, "_vectors", lambda texts: np.ones((len(texts), 1)))


def test_ticketing_five_layers_reopen_and_undo(client):
    items = matrix(
        point("锁座成功后返回锁座编号"), point("锁座成功后返回座位编号"),
        point("查询座位图返回座位状态"), point("查询座位图返回座位票价"),
        point("提交退票申请"), point("阶梯退票试算手续费"), point("阶梯退票试算应退金额"),
        point("两人同时锁座只允许一人成功"), point("开场前24小时退票试算手续费"),
        point("重复退票不得重复退款"), point("支付成功"), point("座位图图例配色保存", source="使用说明"),
    )
    url, card = seed(items=items)
    with SessionLocal() as db:
        job = db.get(GenerationJob, card["job_id"])
        job.state["confirmed"] = dict(selected_scopes=["选座锁座与阶梯退票"])
        jobs.save(job)
        db.commit()
    url = url.removesuffix("/refine")
    actions = ("refine", "scenarios", "flows", "risk", "impact")
    for revision, action in enumerate(actions, 3):
        result = apply(client, url + "/" + action, revision)
    assert client.get(url.removesuffix("/matrix")).json()["messages"][-1]["cards"][0] == result
    assert result["refinement"]["retained"] == len(items)
    assert all(all(row[k] == v for k, v in original.items()) for row, original in zip(result["items"], items, strict=True))
    scenes = result["scenarios"]
    assert [s["point_ids"] for s in scenes["groups"][:4]] == [
        ["T01", "T02"], ["T03", "T04"], ["T05"], ["T06", "T07"]]
    flows = scenes["flows"]
    seat, refund, race, window, double, unrelated, legend = flows["groups"]
    assert seat["scene_ids"] == ["S002", "S001"] and "锁座" in seat["title"]
    assert refund["scene_ids"] == ["S004", "S003"] and "退票" in refund["title"]
    assert "支付" not in seat["title"] and unrelated["title"] == "支付成功"
    assert [f["kind"] for f in (race, window, double)] == ["异常", "边界", "异常"]
    assert race["priority"] == refund["priority"] == "P0"
    risk = flows["risk"]
    assert risk["ratings"][double["id"]]["minimum"] == "smoke"
    impact = risk["impact"]
    assert all(impact["ratings"][f["id"]]["included"] for f in (seat, refund, race, window, double))
    assert impact["ratings"][legend["id"]]["category"] == "暂缓"
    for revision, action in enumerate(reversed(actions), 8):
        undone = apply(client, url + "/" + action, revision, undo=True)
    assert not undone.get("scenarios") and undone["refinement"] is None
    with SessionLocal() as db:
        job = db.get(GenerationJob, card["job_id"])
        assert jobs.card_of(job, "coverage")["items"] == items
        assert job.status == "coverage" and not jobs.card_of(job, "case_drafts")


def aggregate(*checks):
    items = matrix(*checks)
    for row in items:
        row["refinement"] = dict(system="通用", decision="保留", priority="P1", manual=row.pop("manual", False))
    original = deepcopy(items)
    scenes = business_scenarios.aggregate(items)["groups"]
    flows = business_flows.aggregate(scenes, items)["groups"]
    assert items == original
    assert sorted(k for g in scenes for k in g["point_ids"]) == [r["id"] for r in items if not r.get("exclusion")]
    assert sorted(k for f in flows for k in f["scene_ids"]) == [s["id"] for s in scenes]
    return scenes, flows


def test_structured_actions_keep_hidden_rejections_and_cutoffs_separate():
    def seat(name, **extra):
        return point(name, business_object="场次座位", operation="提交锁座", **extra)

    scenes, flows = aggregate(
        seat("核对编号"), seat("核对状态"), seat("核对提示", expected="该座位已售，不能锁座"),
        seat("核对到期释放", precondition="距开场不足一小时"), seat("核对数量", dimension="并发与幂等"),
        point("选择可售座位"), seat("另一个入口", manual=True), seat("人工排除", exclusion="忽略"),
    )
    assert scenes[0]["point_ids"] == ["T01", "T02"]
    assert [g["kind"] for g in flows] == ["业务流程", "异常", "边界", "异常", "独立场景"]
    assert flows[0]["scene_ids"] == ["S005", "S001"]


@pytest.mark.parametrize("change", [
    dict(precondition="另一场演出"), dict(source="第二版.md · 字符 1–50"), dict(clarification="已另行确认"),
    dict(split_from="T90"), dict(selected=False), dict(action="补充"), dict(manual=True),
])
def test_conflicting_scope_prevents_grouping(change):
    scenes, flows = aggregate(point("锁座成功后返回锁座编号"), point("锁座成功后返回座位状态", **change),
                              point("查询座位图返回座位状态"))
    assert len(scenes) == 3
    assert any(g["scene_ids"] == ["S002"] for g in flows)


def test_do_not_infer_ticketing_from_mixed_or_weak_signals():
    checks = ["查询车位图", "锁定车位", "停车车票查费", "支付成功", "申请退款", "核对手续费",
              "航班选座成功", "机票锁座成功", "取消锁座", "锁座成功后提交退票申请", "锁座接口说明"]
    scenes, flows = aggregate(*(point(s) for s in checks))
    assert len(scenes) == len(flows) == len(checks)


def test_rate_time_and_negative_outcomes_do_not_mix():
    checks = ["开场前24小时退票试算手续费", "开场后24小时退票试算手续费", "阶梯退票试算手续费10%",
              "阶梯退票试算手续费20%", "退票试算手续费为零", "逾期不可退票", "提交退票申请"]
    scenes, flows = aggregate(*(point(s) for s in checks))
    assert len(scenes) == len(flows) == len(checks)
    assert [f["kind"] for f in flows[:2]] == ["边界", "边界"]
    assert flows[4]["kind"] == "边界" and flows[5]["kind"] == "异常"


def test_only_explicit_side_branches_can_be_deferred():
    rows = matrix(point("座位图图例配色保存", source="使用说明"), point("退票说明排版保存", source="使用说明"),
                  point("查询条件重置", expected="锁座状态保持一致", source="使用说明"))
    notes, _ = point_evaluation.evaluate(rows, "票务", {})
    for row, note in zip(rows, notes, strict=True):
        row["refinement"] = note
    scenes = business_scenarios.aggregate(rows)["groups"]
    flows = business_flows.aggregate(scenes, rows)["groups"]
    risk = risk_scope.assess(flows, scenes, rows)

    def categories(scope):
        state = dict(confirmed=dict(selected_scopes=[scope]))
        report = change_impact.assess(flows, scenes, rows, risk, state)
        return [report["ratings"][g["id"]]["category"] for g in flows]

    assert categories("选座锁座与阶梯退票") == ["暂缓", "暂缓", "直接影响"]
    assert categories("选座锁座与阶梯退票，调整图例配色和退票说明排版")[:2] == ["直接影响", "直接影响"]
    assert categories("会员管理")[:2] == ["谨慎保留", "谨慎保留"]


def test_only_steps_with_unambiguous_ticket_evidence_can_join():
    scenes, flows = aggregate(
        point("核对分档规则", business_object="退票", operation="匹配退票档位"),
        point("核对应退金额", business_object="阶梯退票", operation="试算手续费"),
        point("提交退票申请"), point("查询退票状态"), point("查询退票状态", source="其他需求"),
        point("锁座成功后提交退票申请"), point("支付成功"),
    )
    assert len(scenes) == 7 and len(flows) == 4
    assert flows[0]["scene_ids"] == ["S001", "S002", "S003", "S004"]
    assert "支付" not in flows[0]["title"]


def test_hidden_thresholds_documents_and_channels_never_collapse():
    scenes, flows = aggregate(
        point("查询座位图返回座位状态", source="甲版.md"), point("查询座位图返回座位票价", source="乙版.md"),
        point("锁座成功", source="甲版.md"), point("锁座成功", source="乙版.md"),
        point("阶梯退票试算手续费", expected="按20%收取"), point("阶梯退票试算手续费", expected="按10%收取"),
        point("线下提交退票申请"), point("线上退票成功"),
    )
    assert len(scenes) == 8
    assert [f["scene_ids"] for f in flows[:2]] == [["S001", "S003"], ["S002", "S004"]]
    assert len(flows) == 6


def test_same_text_does_not_override_ignored_scopes_or_evidence():
    checks = matrix(point("开场前退票试算手续费"), point("开场前退票试算手续费", evidence_ids=["E03"]),
                    point("开场前退票试算手续费"), point("线下退票试算手续费"))
    notes, summary = point_evaluation.evaluate(checks, "阶梯退票", dict(ignored_scopes=["线下退票"]))
    assert summary["merged"] == 1 and notes[-1]["decision"] == "范围外"
    assert notes[1]["decision"] == "保留" and notes[1]["priority"] == "P0"


def test_mixed_parking_work_does_not_absorb_or_discard_ticket_fields():
    checks = matrix(point("锁座成功返回座位编号"), point("锁座成功返回锁座编号"),
                    point("按车牌查费返回待支付金额"), point("按车牌查费返回已支付金额"))
    notes, summary = point_evaluation.evaluate(checks, "停车场对接与选座", dict(selected_scopes=["停车缴费", "选座锁座"]))
    assert summary["retained"] == 4
    for row, note in zip(checks, notes, strict=True):
        row["refinement"] = note
    assert [g["point_ids"] for g in business_scenarios.aggregate(checks)["groups"]] == [["T01", "T02"], ["T03", "T04"]]


def test_ticketing_conditions_remain_distinct_even_if_one_check_is_incomplete():
    checks = matrix(point("锁座成功后返回座位编号"), point("锁座成功后返回座位编号", precondition="已选座"),
                    point("退票试算手续费"), point("退票试算手续费", expected="按20%收取"))
    _, summary = point_evaluation.evaluate(checks, "票务", {})
    assert summary["merged"] == 0


def test_ticketing_risk_in_prior_scenarios_preserves_individual_points():
    checks = matrix(point("锁座成功"), point("锁座", expected="超卖时拒绝"), point("查询座位图"))
    scenes = [dict(id="S1", system="通用", title="锁座", priority="P0", decision="保留", point_ids=["T01", "T02"]),
              dict(id="S2", system="通用", title="查询座位图", priority="P1", decision="保留", point_ids=["T03"])]
    flows = business_flows.aggregate(scenes, checks)
    assert flows["protected"] == 1 and flows["groups"][0]["kind"] == "异常" and flows["grouped"] == 0


def test_explicit_performance_ids_and_cutoffs_never_share_scenes():
    scenes, flows = aggregate(point("场次A查询座位图"), point("场次B查询座位图"), point("场次B锁座成功"),
                              point("场次A锁座成功"), point("距开场72h退票试算手续费"), point("距开场24h退票试算手续费"))
    assert len(scenes) == 6
    assert [f["scene_ids"] for f in flows[:2]] == [["S001", "S004"], ["S002", "S003"]]
    assert [f["kind"] for f in flows[2:]] == ["边界", "边界"]


def test_negative_actions_never_turn_into_positive_steps():
    checks = ["查询座位图", "不锁定座位", "无需锁座", "选座订单支付成功",
              "提交退票申请", "未提交退票申请", "免提交退票申请", "退票成功"]
    scenes, flows = aggregate(*(point(text) for text in checks))
    assert len(scenes) == len(checks)
    assert [g["scene_ids"] for g in flows if g["kind"] == "业务流程"] == [["S001", "S004"], ["S005", "S008"]]
    assert all("锁座" not in g["title"] for g in flows if g["kind"] == "业务流程")


def test_ticketing_core_actions_and_races_have_explicit_evidence():
    points = ["查询座位图", "选择可售座位", "锁座成功", "提交购票订单", "购票订单支付成功", "门票出票成功", "多人同时抢座"]
    scenes, flows = aggregate(*(point(text) for text in points))
    assert flows[0]["scene_ids"] == [s["id"] for s in scenes[:-1]]
    assert flows[-1]["kind"] == "异常" and flows[-1]["scene_ids"] == ["S007"]


@pytest.mark.parametrize("first,second", [
    ("手续费100分", "手续费200分"), ("手续费100元", "手续费100分"),
    ("费率为0.10", "费率为0.20"), ("按第一档计费", "按第二档计费"),
    ("应退90元，手续费10元", "手续费90元，应退10元"),
    ("应退金额上限为100元", "应退金额下限为100元"),
    ("应退金额 > 100元", "应退金额 < 100元"),
])
def test_distinct_fees_and_tiers_in_structured_expectations(first, second):
    scenes, _ = aggregate(*(point("退票试算手续费", expected=fee) for fee in (first, second)))
    assert len(scenes) == 2


@pytest.mark.parametrize("title,expected,kind", [
    ("退票说明排版保存", "开场后24小时内可退", "边界"),
    ("座位图图例配色保存，售罄时拦截提交", "", "异常"),
    ("退票说明排版保存，申请时限上限为三天", "", "边界"),
    ("退票说明排版保存，时段参数为空", "", "边界"),
])
def test_side_branch_cannot_defer_a_protected_flow(title, expected, kind):
    row = dict(point(title, expected=expected, source="使用说明"), id="T01")
    notes, _ = point_evaluation.evaluate([row], "票务", {})
    row["refinement"], = notes
    scenes = business_scenarios.aggregate([row])["groups"]
    flows = business_flows.aggregate(scenes, [row])["groups"]
    risk = risk_scope.assess(flows, scenes, [row])
    assert flows[0]["kind"] == kind and risk["ratings"]["F001"]["minimum"] == "standard"
    state = dict(confirmed=dict(selected_scopes=["选座锁座与阶梯退票"]))
    impact = change_impact.assess(flows, scenes, [row], risk, state)
    assert impact["ratings"]["F001"]["category"] == "关联回归"
    state["confirmed"]["custom_note"] = "修改座位图图例配色、退票说明排版"
    impact = change_impact.assess(flows, scenes, [row], risk, state)
    assert impact["ratings"]["F001"]["category"] == "直接影响"


def test_explicit_operations_outside_ticketing_routes_keep_generic_grouping():
    rows = [point("核对" + field, business_object="选座订单", operation="查询订单") for field in ("客户名", "订单号")]
    scenes, flows = aggregate(*rows, point("锁座成功"))
    assert scenes[0]["point_ids"] == ["T01", "T02"] and scenes[0]["title"] == "选座订单 · 查询订单"
    assert len(flows) == 2


@pytest.mark.parametrize("expected,kind", [
    ("已核销，系统拦截", "异常"), ("申请被驳回", "异常"),
    ("最晚可在演出前 24 小时提出申请", "边界"),
])
def test_structured_refund_exceptions_cannot_join_success(expected, kind):
    scenes, flows = aggregate(point("提交退票申请", expected="申请成功"), point("提交退票申请", expected=expected),
                              point("退票成功"))
    assert len(scenes) == 3
    assert flows[0]["scene_ids"] == ["S001", "S003"]
    assert flows[1]["scene_ids"] == ["S002"] and flows[1]["kind"] == kind


def test_performance_id_separator_does_not_change_tickets():
    _, flows = aggregate(point("场次：A 查询座位图"), point("场次：B 锁座成功"), point("场次A 锁座成功"))
    assert [f["scene_ids"] for f in flows] == [["S001", "S003"], ["S002"]]
