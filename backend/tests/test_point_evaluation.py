"""Guardrails for semantic coverage triage, with deterministic local vectors."""
from copy import deepcopy

import numpy as np
import pytest

from app.services import point_evaluation as ev


def point(text, source="禅道任务 甲", **fields):
    return dict({"point": text, "source": source, "dimension": "主流程", "action": "新增", "selected": True},
                **fields)


def evaluate(*rows, **context):
    confirmed = dict(selected_scopes=["车牌查费与缴费", "停车场对接", "车位数据落库"])
    confirmed.update(context)
    cases = [dict(row, id=f"T{i+1}") for i, row in enumerate(rows)]
    original = deepcopy(cases)
    notes, stats = ev.evaluate(cases, "停车场系统对接", confirmed)
    assert cases == original
    assert stats["original"] == stats["retained"] + sum(
        stats[k] for k in ("merged", "technical", "out_of_scope", "excluded"))
    for note in notes:
        if note["decision"] == "合并":
            dest = notes[int(note["duplicate_of"][1:]) - 1]
            assert dest["system"] == note["system"] and dest["decision"] in ("保留", "待确认")
    return notes, stats


@pytest.fixture(autouse=True)
def identical_vectors(monkeypatch):
    # Deliberately make all cosines one to exercise safeguards against lookalikes.
    monkeypatch.setattr(ev, "_vectors", lambda texts: np.ones((len(texts), 1), dtype=np.float32))


def test_route_from_unique_task_date_and_avoid_cross_vendor_merges():
    dates = {"任务 深富士": "20250710", "禅道任务 甲": "20250710", "任务 飞进": "20250729",
             "任务 博思高": "20250814", "禅道任务 乙": "20250729"}
    text = "停车场对接按标准功能完成车牌查费、缴费、出场全流程"
    rows = [point(text, key) for key in dates] + [point(text, "确认范围")]
    notes, stats = evaluate(*rows, _task_dates=dates)
    assert stats["retained"] == 4
    assert [n["system"] for n in notes] == ["深富士", "深富士", "飞进", "博思高", "飞进", "跨系统通用"]
    assert all(n["priority"] == "P0" for n in notes)
    dates["任务 飞进"] = dates["禅道任务 甲"]
    assert evaluate(*rows, _task_dates=dates)[0][1]["system"] == "跨系统通用"


def test_distinguish_references_and_actionable_checks():
    doc = "富士智能接口.docx · 字符 1–80 · 第 1 行 · 测试"
    rows = [point(t, doc) for t in ["请求地址和请求方式为POST", "检查字段大小和类型",
                                    "签名被篡改时接口拒绝请求", "验证支付金额分转元换算一致",
                                    "验证新增人员接口可保存", "同一编号重复缴费不产生重复扣款"]]
    notes, _ = evaluate(*rows)
    assert [n["decision"] for n in notes] == ["仅参考", "仅参考", "保留", "保留", "范围外", "保留"]
    assert notes[-1]["priority"] == "P0"
    assert notes[3]["kind"] == "接口校验" and notes[3]["system"] == "深富士"


@pytest.mark.parametrize("first,second", [
    ("微信扫码枪", "支付宝扫码枪"), ("工行", "建行"), ("对内", "对外"),
    ("30分钟以内", "恰好30分钟"), ("50积分", "75积分"), ("开启", "关闭"),
    ("不允许", "允许"), ("IsAreaDetail=0", "IsAreaDetail=1"), ("多次", "一次"),
    ("失败时", "成功时"), ("totalParkingLot", "internalTotalParkingLot"),
])
def test_different_conditions_survive_maximum_similarity(first, second):
    notes, stats = evaluate(*(point("验证停车场对接中" + s + "支付方式可被识别并完成支付")
                              for s in (first, second)))
    assert stats["retained"] == 2


def test_semantic_match_and_technical_fallback(monkeypatch):
    rows = [point("验证用户修改车牌后可保存"), point("用户修改车牌后保存并回显")]
    notes, stats = evaluate(*rows)
    assert stats["merged"] == 1 and "语义相似度" in next(n["reason"] for n in notes if n.get("duplicate_of"))
    monkeypatch.setattr(ev, "_vectors", lambda _: None)
    notes, stats = evaluate(*rows, rows[0])
    assert stats["merged"] == 1 and "未使用向量" in stats["method"]


def test_protect_evidence_and_endpoints():
    text = "同一编号重复提交不重复缴费"
    rows = [point(text, source=f"博思高.doc · 字符 {start}–{start + 30} · 第 1 行") for start in (1, 32)]
    rows.extend([point(text, expected=s) for s in ("拒绝", "提示并忽略")])
    rows.extend([point(text, action="待确认", selected=False), point(text, exclusion="人工排除")])
    notes, stats = evaluate(*rows)
    assert stats["merged"] == 0 and stats["excluded"] == stats["pending"] == 1


def test_explicit_scope_wins():
    notes, stats = evaluate(point("验证分区车位数据是否在前端页面呈现需与前端确认，未确认前不将呈现作为预期"),
                            point("车位数据落库，前端不呈现"), point("对外车位数据落库并展示"),
                            point("验证已忽略支付渠道"), ignored_scopes=["已忽略支付渠道"],
                            answers=[dict(question="车位数需要展示吗", answer="仅数据落库校验，前端暂不呈现")])
    assert [n["decision"] for n in notes] == ["范围外", "保留", "待确认", "范围外"]


def test_no_parking_assumptions_on_unrelated_jobs():
    rows = [dict(point("人员信息接口返回姓名字段", "报表.doc · 字符 1–80"), id="T1")]
    assert ev.evaluate(rows, "组织管理", {})[1]["ready"] == 1
