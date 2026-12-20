"""Behavioral contracts for field aggregation; no generation, model or database required."""
from copy import deepcopy

from app.services.business_scenarios import aggregate


def check(point, *, system="深富士", decision="保留", priority="P1", source="禅道任务", **fields):
    return dict(point=point, source=source, selected=decision=="保留", action="新增" if decision=="保留" else "待确认",
                refinement=dict(system=system, priority=priority, decision=decision), **fields)


def review(*items):
    rows = [dict(row, id="T" + str(index)) for index, row in enumerate(items, 1)]
    original = deepcopy(rows)
    result = aggregate(rows)
    assert rows == original
    assert result == aggregate(rows)
    active = {r["id"] for r in rows if not r.get("exclusion")}
    ids = [i for g in result["groups"] for i in g["point_ids"]]
    assert len(ids) == len(set(ids)) == result["original"] == len(active)
    assert set(ids) == active
    assert result["total"] == result["grouped"] + result["singles"] == result["ready"] + result["pending"]
    assert len({g["id"] for g in result["groups"]}) == result["total"]
    return result


def test_payment_quote_fields_one_scene_not_other_flows():
    result = review(
        check("验证算费返回的订单总金额以分为单位，与车票查费金额一致"),
        check("验证按车票查费返回的待支付金额字段，单位为分", priority="P0"),
        check("验证按车票查费返回的已支付金额字段"),
        check("验证按车票查费返回的已优惠金额字段"),
        check("验证缴费后超时再次查费时重新计算待支付金额"),
        check("验证缴费通知失败时返回错误消息"),
        check("验证交易订单列表实际已支付金额与记录一致"),
    )
    assert result["total"] == 4
    g = result["groups"][0]
    assert "查费" in g["title"] and g["priority"] == "P0"
    assert g["point_ids"] == ["T1", "T2", "T3", "T4"]


def test_system_decision_and_exclusion_boundaries():
    rows = [check("获取停车场" + field + "数量", system=s, decision=decision)
            for s in ("深富士", "博思高", "飞进", "跨系统通用")
            for decision in ("保留", "待确认") for field in ("总车位", "剩余车位", "占用车位")]
    result = review(*rows, check("获取总车位数量", exclusion="合并至 T01"))
    assert result["ready"] == result["pending"] == 4
    assert all(len(g["point_ids"]) == 3 for g in result["groups"])


def test_unknowns_and_different_branches_survive():
    result = review(*(check(p) for p in [
        "缴费成功时返回交易编号", "缴费失败时返回错误信息", "重复缴费不重复扣款",
        "分区车位数据IsAreaDetail为1时返回分区明细", "分区车位数据IsAreaDetail为0时不返回分区明细",
        "SSO开启同一车牌多账号支付时提示", "SSO关闭同一车牌多账号支付时隐藏提示",
        "验证微信扫码枪支付", "验证支付宝扫码枪支付", "积分抵现50积分抵扣2元", "积分抵现75积分抵扣3元",
        "预订餐位", "修改库存", "停车30分钟以内免费", "停车恰好30分钟免费",
    ]))
    assert result["total"] == 15


def test_source_guards_for_ambiguous_parameter_names():
    result = review(*(check("验证" + name + "缺失时接口应拒绝请求",
                            source=f"接口.doc · 字符 {start}–{start+30} · 第 1 行")
                      for start in (1, 50) for name in ("CompanyID", "ParkingID")))
    assert result["total"] == 2


def test_generic_structured_points_and_preconditions():
    rows = [check("验证返回" + field + "字段", system="通用", business_object="销售订单", operation=operation,
                  precondition=precondition)
            for operation in ("查询订单", "导出订单") for precondition in ("总部账号", "门店账号")
            for field in ("客户名", "订单号")]
    result = review(*rows)
    assert result["total"] == 4 and result["singles"] == 0
    assert not review(check("已排除", exclusion="无关"))["groups"]


def test_same_field_different_operations_and_config_lifecycles():
    data = ["验证不同车场按配置的积分兑换比例计算积分抵现金额", "验证积分抵现规则状态为有效时生效",
            "验证会员积分兑换停车时长前需完成车牌绑定校验", "停车说明发布设置保存后按配置生效",
            "按车场展示停车说明", "停车说明编辑器文件和表格功能可用",
            "验证手动入场后车位占用更新", "验证车场剩余车位",
            "验证无需缴费时返回提示与空订单", "无牌车出场时费用为0，自动抬闸"]
    assert review(*(check(t) for t in data))["total"] == len(data)


def test_adjacent_fragments_share_a_flow_only_with_positive_evidence():
    result = review(*(check(text, source=f"对接.doc · 字符 {pos}–{pos+9} · 原字段")
                      for pos, text in [
                          (1, "缴费请求中停车卡号为非必填字段，不传时仍可正常处理"),
                          (11, "缴费请求中 Reason 传空字符串时可正常处理并返回成功"),
                          (11, "缴费请求携带优惠券列表，校验商户名称"),
                          (11, "缴费请求携带交易编号，校验对应记录")]))
    assert result["total"] == 3 and result["groups"][0]["point_ids"] == ["T1", "T2"]


def test_ambiguous_vehicle_types_and_discounts_do_not_share_a_checklist():
    rows = [check(t, source="场库接口.doc · 字符 1–80 · 第 4 行") for t in (
        "修改优惠券使用状态接口不传CouponCode时失败", "创建纸质优惠券不传CouponValue时失败",
        "临时车校验停车记录字段缺失时返回错误", "储值车校验停车记录字段缺失时返回错误")]
    assert review(*rows)["total"] == 4


def test_scene_name_exposes_the_distinguishing_configuration():
    prices = ["停车积分抵扣按50积分抵扣2元核算", "配置停车积分抵现50积分抵扣2元",
              "停车积分抵扣按75积分抵扣3元核算", "配置停车积分抵现75积分抵扣3元"]
    first, second = review(*[check(t) for t in prices])["groups"]
    assert "50积分" in first["title"] and "75积分" in second["title"]


def test_cross_day_and_boundary_variants_do_not_collapse():
    rows = [check(t) for t in ("验证停车时长超过30分钟但不足1小时时的计费结果",
                               "验证停车时长超过1小时后每30分钟跳价一次的计费结果",
                               "核对车票查费的停车总费用", "跨天场景下按车票查费的停车总费用")]
    assert review(*rows)["total"] == 4


def test_different_service_operations_have_distinct_names():
    rows = [check(t, source="支付接口.doc · 字符 1–60 · 示例") for t in (
        "核对按车票查费的待支付金额", "核对查费返回的金额字段与车场计费一致",
        "核对实际出场返回的停车费", "核对缴费通知对应的停车费")]
    result = review(*rows)
    assert result["groups"][0]["point_ids"] == ["T1", "T2"]
    assert result["total"] == 3


def test_significant_bounds_are_visible_and_endpoints_do_not_mix():
    source = "收费.doc · 字符 21–105 · 金额"
    rows = [check(f"停车时长{qualifier}30分钟时免费{tail}") for qualifier in ("恰好", "超过")
            for tail in ("", "并展示金额")]
    groups = review(*rows)["groups"]
    assert len(groups) == 2 and groups[0]["title"] != groups[1]["title"]
    no_merge = review(check("验证查费返回计费时间", source=source),
                      check("验证车牌查费接口传入停车场编码时返回对应停车记录", source=source))
    assert no_merge["total"] == 2
