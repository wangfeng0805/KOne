"""Strategy selection is nested, explainable and never mutates the review."""
from copy import deepcopy

import pytest

from app.services.risk_scope import assess


def evaluate(specs):
    flows, scenes, rows = [], [], []
    for i, spec in enumerate(specs):
        title, priority, detail = spec
        checks = detail.get("checks", [title])
        ids = [f"S{i}-{j}" for j in range(len(checks))]
        decision = detail.get("decision", "保留")
        flows.append(dict(id=f"F{i}", scene_ids=ids, title=title, kind=detail.get("kind", "独立场景"),
                          system="示例系统", priority=priority, decision=decision))
        for j, (sid, text) in enumerate(zip(ids, checks)):
            pid = f"T{i}-{j}"
            scenes.append(dict(id=sid, title=text, point_ids=[pid]))
            rows.append(dict(id=pid, point=text, dimension=detail.get("dimension", "主流程"),
                             action="新增" if decision=="保留" else "待确认", selected=decision=="保留",
                             refinement=dict(kind=detail.get("type", "业务场景"), priority=priority,
                                             necessity=detail.get("necessity", "应测"), decision=decision)))
    rows.append(dict(id="outside", point="支付回调重复扣款", exclusion="范围外"))
    original = deepcopy((flows, scenes, rows))
    report = assess(flows, scenes, rows)
    assert original == (flows, scenes, rows)
    assert report == assess(flows, scenes, rows)
    assert report["original"] == len(flows) == len(report["ratings"])
    assert all(item["reason"].strip() for item in report["ratings"].values())
    return report


@pytest.mark.parametrize("title,priority,detail,minimum", [
    ("标准功能（车牌查费/缴费/出场）可正常走通", "P0", {}, "smoke"),
    ("车牌缴费 · 查询车辆 → 核对缴费通知 → 核验出场 → 订单对账", "P0", {"kind":"业务流程"}, "smoke"),
    ("按车票查费返回停车总费用、已优惠金额、已支付金额、待支付金额", "P0", {}, "smoke"),
    ("同车牌多账号发起支付与小程序提示", "P0", {}, "smoke"),
    ("缴费通知 · 请求鉴权与签名异常", "P0", {"kind":"异常"}, "smoke"),
    ("相同的支付通知重复提交时不产生重复缴费记录", "P1", {}, "smoke"),
    ("缴费 Amount 与 OutstandingAmount 不相等时接口返回错误", "P1", {}, "smoke"),
    ("金额以分为单位，传入单位错误（按元传入）", "P2", {}, "smoke"),
    ("核心下单流程成功", "P0", {}, "smoke"),
    ("重复退款导致二次扣款", "P2", {}, "smoke"),
    ("停车说明 · 创建 → 启用发布 → 核对车场展示", "P0", {"kind":"业务流程"}, "standard"),
    ("车牌颜色枚举取值影响车牌查费/缴费/出场", "P0", {}, "standard"),
    ("并发或重复提交时，业务结果应如何处理？", "P0", {"type":"风险场景","necessity":"人工保留"}, "standard"),
    ("分区车位同步 · 查询车场总量 → 分区落库", "P1", {"kind":"业务流程"}, "standard"),
    ("权限校验", "P2", {"dimension":"权限"}, "standard"),
    ("超过1小时后每30分钟跳价一次、增加2元", "P2", {"kind":"边界"}, "standard"),
    ("无牌车出场时需缴纳费用", "P2", {"kind":"异常"}, "standard"),
    ("缴费后恰好15分钟离场", "P1", {"kind":"边界"}, "standard"),
    ("回归受影响的库存写入", "P2", {"dimension":"回归影响"}, "standard"),
    ("历史数据", "P2", {"necessity":"人工保留"}, "standard"),
    ("AccessCode缺失或错误时不完成缴费通知", "P1", {"type":"接口校验"}, "smoke"),
    ("请求签名校验失败时拒绝访问", "P1", {"type":"接口校验"}, "standard"),
    ("签名错误或缺失时接口拒绝请求", "P1", {"type":"接口校验"}, "standard"),
    ("AccessCode错误时接口拒绝请求", "P1", {"type":"接口校验"}, "standard"),
    ("按规则跨段计费时区间不可重叠", "P1", {"type":"接口校验"}, "standard"),
    ("检查超时免费时长计算", "P1", {"type":"接口校验"}, "standard"),
    ("优惠金额达到上限", "P1", {"type":"接口校验"}, "standard"),
    ("优惠券在到期时刻不可用", "P1", {"type":"接口校验"}, "standard"),
    ("核对停车缴费流程是否完成", "P1", {"type":"接口校验"}, "standard"),
    ("多券叠加开关", "P1", {"type":"接口校验"}, "standard"),
    ("额度余额不足", "P1", {"type":"接口校验"}, "standard"),
    ("核对远程开闸/关闸", "P1", {"type":"接口校验"}, "standard"),
    ("金额输入区域旁的文案展示", "P2", {}, "full"),
    ("查询分页可选字段为空时正常返回", "P1", {"type":"接口校验"}, "full"),
    ("停车说明标签内容为空或超长时的展示处理", "P2", {"kind":"边界"}, "full"),
])
def test_minimum_scope(title, priority, detail, minimum):
    assert evaluate([(title, priority, detail)])["ratings"]["F0"]["minimum"] == minimum


def test_indivisible_flows_pending_and_nested_counts():
    report = evaluate([
        ("交易受理", "P1", dict(kind="业务流程", checks=["查询状态","重复支付不能二次扣款","检查出场"])),
        ("核对订单", "P1", dict(decision="待确认", checks=["支付通知签名无效时拒绝入账","核对记录"])),
        ("修改车牌次数上限", "P0", {}),
        ("标签排序", "P2", dict(decision="待确认")),
    ])
    expected = dict(smoke=(2,1,1,5,3), standard=(3,2,1,6,4), full=(4,2,2,7,4))
    for tier, values in expected.items():
        data = report["strategies"][tier]
        assert data["title"] and data["summary"]
        assert tuple(data[k] for k in ("total","ready","pending","point_count","ready_points")) == values


def test_empty_has_no_synthetic_minimum():
    assert all(s["total"]==0 for s in evaluate([])["strategies"].values())
