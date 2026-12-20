"""Change evidence must be stronger than a technical example or a loose field match."""
from copy import deepcopy

import pytest

from app.services import change_impact


def assess(text="车位预约", *, scope="停车场对接，核对车牌查费、车位数量与积分兑换比例",
           tier="standard", source="标准接口.docx", others=(), priority="P1", manual=False,
           docs=(), note="", answer="", dimension="主流程"):
    groups = [dict(id="F1", title=text, scene_ids=["S1"], decision="待确认", priority=priority, system="系统A")]
    items = [dict(id=str(i), point=t, source=source, dimension=dimension, selected=False,
                  refinement=dict(kind="业务场景", manual=manual))
             for i, t in enumerate([text, *others])]
    scenes = [dict(id="S1", point_ids=[p["id"] for p in items], title=text)]
    risk = dict(ratings={"F1": dict(minimum=tier)}, strategies={"standard": dict(total=int(tier!="full"))})
    state = dict(confirmed=dict(selected_scopes=[scope] if scope else [], custom_note=note,
                                answers=[dict(answer=answer)]), _impact_sources=docs)
    if docs:
        state["messages"] = [dict(cards=[dict(type="zentao_story", _taskChecked=[91],
            taskSources=[dict(attachment_id=1, source_type="zentao_task", title="禅道任务 #91", status="ok")])])]
    args = groups, scenes, items, risk, state
    before = deepcopy(args)
    r = change_impact.assess(*args)
    assert args == before
    assert r == change_impact.assess(*args)
    rating = r["ratings"]["F1"]
    assert r["baseline"] == int(tier!="full")
    assert r["pending"] == r["total"] == int(rating["included"])
    assert r["point_count"] == r["total"]*len(items)
    assert r["ready"] == r["ready_points"] == 0
    assert r["deferred"] == r["baseline"] - r["total"]
    assert rating["reason"] and r["summary"]
    return rating["category"]


@pytest.mark.parametrize("item", ["车位预约", "区域管理 · 创建 → 修改 → 删除", "车场经度及纬度输入校验",
                                  "通用查询条件重置", "启用禁用车位接口", "核对储值车字段集", "车辆预约"])
def test_side_branch_deferred_only_without_change_evidence(item):
    assert assess(item) == "暂缓"
    assert assess(item, note="新增"+item) == "直接影响"


@pytest.mark.parametrize("options,category", [
    ({"scope": ""}, "谨慎保留"),
    ({"scope": "常规测试"}, "谨慎保留"),
    ({"tier": "smoke"}, "核心保障"),
    ({"tier": "full"}, "完整测试"),
    ({"priority": "P0"}, "核心保障"),
    ({"manual": True}, "核心保障"),
    ({"source":"确认范围"}, "直接影响"),
    ({"answer":"本期包含预约车位"}, "直接影响"),
    ({"docs":[(1,"zentao_task","## 任务描述\n支持预约车位")]}, "直接影响"),
    ({"docs":[(1,"zentao_task","## 任务描述\n支持查费\n[正文图片1 识别文字]\n支持预约车位")]}, "暂缓"),
    ({"scope":"支持预约车位和车场查费"}, "直接影响"),
    ({"others":["分区车位数量核对与落库"]}, "直接影响"),
    ({"others":["未知关联场景"]}, "谨慎保留"),
    ({"scope":"停车缴费，全量回归所有接口"}, "谨慎保留"),
])
def test_scope_and_evidence(options, category):
    assert assess(**options) == category


@pytest.mark.parametrize("check", ["错误放行", "权限不足", "支付签名失败", "重复退款",
                                   "车场编号映射", "实付金额核对", "分区剩余车位统计", "车位数据不一致", "进出方向字段校验", "超时重新计费"])
def test_one_dependency_protects_entire_group(check):
    assert assess(others=[check]) in {"关联回归","直接影响"}
    assert assess("车位预约校验" + check) in {"关联回归","直接影响"}


def test_non_parking_and_unknown_material():
    assert assess("导出报表", scope="会员退款") == "谨慎保留"
    assert assess("退款状态回调", scope="会员退款") == "直接影响"
    assert assess("查询条件重置", scope="订单退款") == "暂缓"
    assert assess("车位预约", scope="会员退款") == "谨慎保留"
    assert assess("未知业务配置") == "谨慎保留"
    assert assess("经纬度", source="禅道任务 #91 地理信息") == "谨慎保留"

def test_ocr_cannot_promote_incidental_venue_fields_or_override_task():
    docs = [(1, "zentao_task", "正文要求新增停车缴费\n[正文图片1 识别文字]\n经纬度")]
    assert assess("经纬度", source="禅道任务 #91 · 字符 1–8", docs=docs) == "直接影响"
    assert assess("经纬度", source="禅道任务 #91 · 字符 24–26", docs=docs) == "暂缓"
    assert assess("经纬度", source="禅道任务 #91 · 字符 24–26", docs=docs, note="本次车场经纬度变更") == "直接影响"


def test_explicit_change_in_generic_scope_protects_title():
    assert assess("验证车场经纬度",scope="停车场地图定位调整") == "直接影响"
    assert assess("储值车资料",scope="停车场缴费",others=["车位数量变化"]) == "关联回归"
    assert assess("创建纸质优惠券，只免当天至23:59:59") == "关联回归"
    assert assess("进出方向字段校验") == "关联回归"


def test_ambiguous_scope_or_incomplete_sources_cannot_prune():
    assert assess("车辆预约", scope="停车场系统对接") == "谨慎保留"
    assert assess("车辆预约", docs=[(1,"zentao_task","[正文图片1 识别文字]内容")]) == "谨慎保留"
    assert assess("车辆预约", docs=[(1,"zentao_task","## 任务描述\n（空）")]) == "谨慎保留"


def test_side_branch_cannot_swallow_another_affected_domain():
    assert assess("发票查询条件重置后仍正确开票", scope="修改开票") == "直接影响"
    assert assess("区域管理中删除区域后车位同步", scope="分区车位同步") == "直接影响"
    assert assess("删除区域后刷新待支付订单取消按钮", scope="待支付订单取消") == "直接影响"


@pytest.mark.parametrize("level", ["flow", "scene"])
def test_protect_changed_title_even_for_generic_child_checks(level):
    f = dict(id="F1", title="重置", scene_ids=["S1"], decision="保留", priority="P1", system="示例")
    s = dict(id="S1", title="重置", point_ids=["T1"])
    p = dict(id="T1", point="查询条件重置", source="说明", refinement={})
    (f if level=="flow" else s)["title"] = "开票流程"
    risk = dict(ratings={"F1": dict(minimum="standard")}, strategies={"standard": dict(total=1)})
    result = change_impact.assess([f], [s], [p], risk, {"confirmed": {"selected_scopes": ["修改开票"]}})
    assert result["total"] == 1
