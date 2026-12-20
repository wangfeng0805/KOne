"""A flow indexes compatible scenarios, never edits the user's checks."""
from copy import deepcopy

import pytest

from app.services import business_flows


def run(*titles, changes=None, scenes=None):
    rows, groups = [], []
    for i, title in enumerate(titles, 1):
        row = dict(id=f"T{i}", point=title, dimension="主流程", action="新增", selected=True, source="接口说明.docx · 第 1 行")
        row.update((changes or {}).get(i, {}))
        rows.append(row)
        group = dict(id=f"S{i}", title=title, system="车场甲", decision="保留", priority="P1", point_ids=[f"T{i}"])
        group.update((scenes or {}).get(i, {}))
        groups.append(group)
    before = deepcopy((rows, groups))
    result = business_flows.aggregate(groups, rows)
    assert (rows, groups) == before
    assert result == business_flows.aggregate(groups, rows)
    assert sorted(s for f in result["groups"] for s in f["scene_ids"]) == sorted(s["id"] for s in groups)
    assert result["original"] == len(groups)
    assert result["ready"] + result["pending"] == result["grouped"] + result["singles"] == result["total"]
    return result


def test_flow_orders_checks_by_execution_and_inherits_highest_priority():
    data = run("缴费成功后车辆出场", "车牌查费请求中的车牌与车场信息", "接收缴费通知并核对交易信息",
               "按车牌查费返回停车总费用", "提交缴费并核对交易标识", "查询交易订单核对出场记录",
               scenes={3: {"priority": "P0"}})
    flow, = data["groups"]
    assert flow["kind"] == "业务流程" and flow["id"] == "F001"
    assert flow["priority"] == "P0" and flow["scene_ids"] == ["S2", "S4", "S5", "S3", "S1", "S6"]
    assert "→" in flow["title"]


def test_protect_hidden_risks_and_boundaries_even_if_the_title_looks_normal():
    data = run("提交缴费并核对交易标识", "接收缴费通知并核对交易信息", "按车牌查费返回停车总费用",
               "缴费成功后车辆出场", "缴费后超过15分钟离场再次计费", "车位预约成功", "取消车位预约",
               "同一车牌多账号同时支付", "未绑定车牌时不能抵扣", "缴费 Amount 与应付金额不相等时提示错误",
               changes={1: dict(dimension="边界值"), 2: dict(point="重复通知时幂等处理"),
                        3: dict(dimension="异常处理"), 4: dict(dimension="并发与幂等")})
    assert data["protected"] == 8
    assert [g["scene_ids"] for g in data["groups"] if g["kind"]=="业务流程"] == [["S6","S7"]]
    assert {g["kind"] for g in data["groups"] if g["scene_ids"][0] in ("S1","S5")} == {"边界"}


@pytest.mark.parametrize("patch", [dict(action="补充"), dict(selected=False), dict(precondition="临时车"),
                                    dict(source="另一个版本.docx · 第 2 行"), dict(refinement={"manual": True}),
                                    dict(split_from="T93"), dict(clarification="需要澄清")])
def test_incompatible_context_or_manual_edit_stays_independent(patch):
    assert run("车位预约成功","取消车位预约",changes={1:patch})["singles"] == 2


def test_separate_systems_pending_and_independent_branches():
    data = run("车位预约成功","取消车位预约","车位预约成功","取消车位预约","车辆预约成功",
               "按车票查费返回停车总费用", "微信扫码枪支付成功","支付宝扫码枪支付成功",
               "车牌查费请求中的车牌与车场信息", "缴费后超时补缴", "未知操作",
               scenes={1:dict(system="乙"),3:dict(decision="待确认"),4:dict(decision="待确认")})
    assert data["pending"] == 1
    assert [g["scene_ids"] for g in data["groups"] if len(g["scene_ids"])>1] == [["S3","S4"]]


def test_reversible_index_for_settings_and_venue_specific_rules():
    data = run("按发布渠道展示停车说明","编辑停车说明正文","保存并启用停车说明发布设置",
               "甲大剧院的积分抵扣规则启停","乙大剧院的积分抵扣适用范围","甲大剧院的积分抵扣适用范围",
               "缴费成功后车辆出场","无牌车入场")
    assert [f["scene_ids"] for f in data["groups"] if len(f["scene_ids"])>1] == [["S2","S3","S1"],["S4","S6"]]


def test_no_guessing_from_two_same_phase_actions_or_unrelated_subjects():
    assert run("按车票查费返回停车总费用","按车票查费返回应缴金额","按车牌查费返回停车总费用",
               "新增区域接口","删除权限组接口","车场积分抵现","积分兑换停车时长")["grouped"] == 0
    assert run()["total"] == 0


def test_different_files_do_not_mix_with_one_generic_summary():
    data = run("车牌查费请求中的车牌与车场信息","接收缴费通知并核对交易信息",
               "车牌查费请求中的车牌与车场信息","接收缴费通知并核对交易信息",
               "标准功能车牌查费/缴费/出场流程",
               changes={3:dict(source="新版.pdf"),4:dict(source="新版.pdf"),5:dict(source="禅道任务 #9")})
    assert [f["scene_ids"] for f in data["groups"]] == [["S1","S2"],["S3","S4"],["S5"]]

def test_distinguish_similar_docs_and_match_only_unique_notification_to_exit():
    data = run("车牌查费请求中的车牌与车场信息", "提交缴费并核对交易标识",
               "识别图片上报场景，车牌识别结果可用于算费", "按车牌查费返回停车总费用",
               "接收缴费通知并核对交易信息", "按标准功能完成车牌查费/缴费/出场",
               changes={3:dict(source="新版.pdf"),4:dict(source="新版.pdf"),5:dict(source="新版.pdf"),
                        6:dict(source="禅道任务 #9")})
    assert [g["scene_ids"] for g in data["groups"]] == [["S1","S2"],["S3","S4","S5","S6"]]


def test_mixed_input_and_zero_limits_are_not_lost():
    data = run("车牌查费请求中的车牌与车场信息", "提交缴费并核对交易标识", "接收缴费通知并核对交易信息",
               "车位预约成功", "取消车位预约", "停车缴费成功",
               changes={1:dict(point="临时车车牌查费"),2:dict(point="储值车提交缴费"),
                        3:dict(point="缴费金额为0时的通知"),4:dict(point="余位不足时不能预约"),
                        6:dict(point="金额小于最小支付值")})
    assert data["protected"] == 3 and data["grouped"] == 0


def test_distinct_modes_pending_and_fields_with_negative_terms():
    data = run("验证车场计费模式字段calCulType的取值与配置一致", "车牌查费/缴费按对应计费模式执行",
               "省略可选字段时的处理","车位预约成功", "取消车位预约",
               changes={3:dict(point="字段缺省时不报错"),4:dict(point="甲大剧院车位预约"),
                        5:dict(point="乙大剧院取消车位预约")})
    assert [g["scene_ids"] for g in data["groups"]] == [["S1","S2"],["S3"],["S4"],["S5"]]
    assert data["groups"][1]["kind"] == "边界"


def test_incompatible_timing_and_approvals_remain_separate():
    data = run("车位预约成功","取消车位预约","提交缴费并核对交易标识","接收缴费通知并核对交易信息",
               changes={1:dict(point="提前30分钟预约"), 2:dict(point="提前60分钟取消"),
                        3:dict(point="微信支付"),4:dict(point="支付宝通知")})
    assert data["grouped"] == 0


def test_hidden_subcheck_in_mixed_scene_is_protected():
    groups = [dict(id="S1", system="甲", title="车位预约成功", decision="保留", priority="P0", point_ids=["a","b"]),
              dict(id="S2", system="甲", title="取消车位预约", decision="保留", priority="P1", point_ids=["c"])]
    data = business_flows.aggregate(groups, [dict(id="a", point="车位预约"), dict(id="b", point="锁定车位", dimension="并发"),
                                             dict(id="c", point="取消车位预约")])
    assert data["grouped"] == 0 and data["protected"] == 1
    assert data["groups"][0]["kind"] == "异常"

def test_parking_payment_can_cover_the_complete_journey_without_swallowing_exceptions():
    data = run("车辆离场","车牌查询","停车费查询","优惠抵扣","支付成功","停车场缴费通知",
               "超时后重新查费","卡券过期无法抵扣","支付成功但回调丢失","会员取消支付")
    assert [f["scene_ids"] for f in data["groups"] if f["kind"]=="业务流程"] == [["S2","S3","S4","S5","S6","S1"]]
    assert all(len(f["scene_ids"])==1 for f in data["groups"][1:])
    assert data["protected"] == 3


def test_general_actions_need_a_parking_context():
    assert run("优惠抵扣","支付成功","查询交易订单核对出场记录")["grouped"] == 0
    assert run("订单查询","支付成功","优惠抵扣")["grouped"] == 0


def test_shared_settings_only_inherit_an_unambiguous_venue():
    data = run("验证甲大剧院积分抵扣规则状态为有效时规则生效", "甲大剧院的积分抵扣适用范围",
               "车场基本信息保存与展示","车场启用状态与可用性","按车场展示缴费说明","配置停车说明的内容与位置",
               changes={2:dict(point="验证规则限定在甲大剧院"),3:dict(point="甲大剧院停车场"),
                        5:dict(point="小程序展示甲大剧院停车场缴费说明")})
    assert data["grouped"] == 3
    assert run("车场基本信息保存与展示","车场启用状态与可用性",
               changes={1:dict(point="甲大剧院停车场"),2:dict(point="乙大剧院停车场")})["grouped"] == 0
