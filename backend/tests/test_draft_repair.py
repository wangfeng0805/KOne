"""Constrained repair runs only in draft review, with a fresh independent verdict."""
from copy import deepcopy
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.services import qa_model, self_review as sr


@pytest.fixture
def data(monkeypatch):
    quote = "| Permission | Mail.Send |"
    docs = {"doc:1": dict(title="需求", text=quote)}
    monkeypatch.setattr(sr.resolution, "_documents", lambda *_: docs)
    job = SimpleNamespace(title="邮件对接", state={"delegation": {"employee":"kasiqa", "sources":[]},
                                               "confirmed": {"selected_scopes":["权限核对"]}})
    point = dict(id="T01", point="核对 Permission 为 Mail.Send", source="需求 · 第 1 行 · " + quote,
                 action="新增", selected=True, dimension="配置项")
    draft = dict(draft_id="dd", point_ids=["T01"], title="保存权限", precondition="已打开设置页面",
                 steps=[dict(step="点击保存", expected="页面提示保存成功", level=0)],
                 attachment_ids=[123], projects=["内部项目"], requirement_ids="#8888", quality=[])
    replacement = dict(draft_id="dd", title="核对发信权限 Mail.Send", precondition="可只读核对应用的授权记录",
                       steps=[dict(step="核对发信应用的 Permission", expected="Permission 为 Mail.Send")])
    return job, docs, point, draft, replacement


def simulate(monkeypatch, replacement, *, after="pass", first=None):
    calls = []
    def ask(task, payload):
        calls.append((task, deepcopy(payload)))
        if task == "repair":
            if replacement is None:
                return None
            return {"repairs": replacement if isinstance(replacement,list) else [replacement]}
        if len(calls)==1:
            return {"results":[dict(draft_id="dd", issues=first if first is not None else ["页面路径缺少依据"])]}
        if after == "offline":
            return None
        if after == "global":
            return {"results":[dict(draft_id="dd", issues=[])], "issues":["跨草稿疑点"]}
        return {"results":[dict(draft_id="dd", issues=[] if after=="pass" else ["仍然缺少依据"])]}
    monkeypatch.setattr(qa_model, "ask", ask)
    return calls


def test_rewrite_then_recheck_with_stable_identity_and_trace(data, monkeypatch):
    job,docs,p,d,new = data
    calls = simulate(monkeypatch,new)
    result = sr.review(None,job,[p],[d])
    assert [k for k,_ in calls] == ["review","repair","review"]
    assert "页面路径缺少依据" in str(calls[1]) and "页面路径缺少依据" not in str(calls[2])
    assert "附件" not in str(calls) and all(k not in str(calls) for k in ("attachment_ids","内部项目","#8888"))
    assert calls[-1][1]["drafts"][0]["steps"][0]["expected"] == "Permission 为 Mail.Send"
    assert result["fixed"] == result["repair_attempted"] == 1 and result["status"]=="passed"
    assert result["issues"]==[] and result["initial_issues"][0]==dict(draft_id="dd",message="页面路径缺少依据")
    assert result["repairs"] == [dict(draft_id="dd",kind="rewrite",point_ids=["T01"])]
    assert d["steps"]==[dict(new["steps"][0],level=0)] and d["title"]==new["title"]
    assert d["draft_id"]=="dd" and d["attachment_ids"]==[123] and d["point_ids"]==["T01"]
    assert d["projects"]==["内部项目"] and "accepted_case_id" not in d


def test_spurious_config_ui_raises_local_finding_even_when_first_model_missed_it(data,monkeypatch):
    job,docs,p,d,new = data
    calls = simulate(monkeypatch,new,first=[])
    result = sr.review(None,job,[p],[d])
    assert result["fixed"]==1 and result["issues"]==[]
    assert any("页面" in i["message"] for i in result["initial_issues"])
    assert [k for k,_ in calls] == ["review","repair","review"]


@pytest.mark.parametrize("outcome",["offline","global","issue"])
def test_failed_independent_review_keeps_original_and_its_issues(data, monkeypatch, outcome):
    job,docs,p,d,new = data
    original = deepcopy(d)
    calls = simulate(monkeypatch,new,after=outcome)
    result = sr.review(None,job,[p],[d])
    assert [k for k,_ in calls]==["review","repair","review"]
    assert d==original and result["status"]=="attention" and result["fixed"]==0 and not result["repairs"]
    assert dict(draft_id="dd",message="页面路径缺少依据") in result["issues"]
    if outcome=="offline":
        assert not result["model_available"]


@pytest.mark.parametrize("version", ["bad-id","duplicate","approval","invent-number","invent-page","new-domain",
                                     "empty","step-id","secret","stale","offline","unchanged","url"])
def test_unsafe_or_invalid_candidate_never_reaches_reviewer(data,monkeypatch,version):
    job,docs,p,d,new = data
    original = deepcopy(d)
    if version=="bad-id":
        new["draft_id"]="external"
    elif version=="duplicate":
        new=[new,new]
    elif version=="approval":
        new["accepted_case_id"]=123
    elif version=="invent-number":
        new["steps"][0]["expected"]="Permission 为 Mail.Send，额度 99"
    elif version=="invent-page":
        new["steps"][0]["step"]="打开新页面，保存 Permission"
    elif version=="new-domain":
        new["steps"][0]["expected"]="退款成功"
    elif version=="empty":
        new["steps"]=[]
    elif version=="step-id":
        new["steps"][0]["attachment_ids"]=[122]
    elif version=="secret":
        new["steps"][0]["step"]="核对明文密钥 Permission"
    elif version=="stale":
        new["steps"][0]["expected"]="Permission 为 Mail.Send，待确认"
    elif version=="offline":
        new=None
    elif version=="unchanged":
        new={k:d[k] for k in ("draft_id","title","precondition","steps")}
    else:
        new["precondition"]="资料见 https://example.invalid"
    calls = simulate(monkeypatch,new)
    result = sr.review(None,job,[p],[d])
    assert [k for k,_ in calls]==["review","repair"]
    assert result["status"]=="attention" and result["fixed"]==0 and result["issues"] and d==original


@pytest.mark.parametrize("version", ["incomplete","conflicting","unresolved","missing","attached","uncertain","excluded",
                                     "unrelated","reused"])
def test_no_rewrite_if_provenance_or_business_decision_is_unresolved(data,monkeypatch,version):
    job,docs,p,d,new = data
    if version=="incomplete":
        p["source"]="需求 · 第 8 行 · 未匹配"
    elif version=="conflicting":
        docs["doc:1"]["text"]+="\n禁止使用 Mail.Send 权限"
    elif version=="unresolved":
        p["unclear"]=True
    elif version=="missing":
        d["point_ids"].append("T02")
    elif version=="attached":
        d["steps"][0]["attachment_ids"]=[1]
    elif version=="uncertain":
        p["point"]="权限是否待定？"
    elif version=="excluded":
        p["exclusion"]="已排除"
    elif version=="unrelated":
        p["point"]="核对退款记录"
    elif version=="reused":
        p["action"]="补充"
    original = deepcopy(d)
    calls = simulate(monkeypatch,new)
    result = sr.review(None,job,[p],[d])
    assert [k for k,_ in calls]==["review"]
    assert d==original and result["status"]=="attention" and result["fixed"]==0


def test_recheck_permissions_before_repair(data,monkeypatch):
    job,docs,p,d,new=data
    calls=simulate(monkeypatch,new)
    def check(db,owner):
        if calls:
            raise HTTPException(403,"撤销")
    monkeypatch.setattr(sr.delegation,"check_access",check)
    with pytest.raises(HTTPException,match="撤销"):
        sr.review(object(),job,[p],[d])
    assert [k for k,_ in calls]==["review"]


def test_versioned_repair_call_is_tool_free(monkeypatch):
    from app.services import llm
    seen=[]
    def create(**kwargs):
        seen.append(kwargs)
        msg=SimpleNamespace(content='{"repairs":[]}')
        return SimpleNamespace(choices=[SimpleNamespace(finish_reason="stop",message=msg)])
    client=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(llm,"chat_client",lambda:client)
    assert qa_model.ask("repair",{"items":[]})=={"repairs":[]}
    assert "tools" not in seen[0] and len(seen[0]["messages"])==2


def test_repair_must_not_reverse_an_explicit_rule(data,monkeypatch):
    job,docs,p,d,new=data
    docs["doc:1"]["text"]="订单禁止退款"
    p.update(point="订单禁止退款",source="需求 · 第 1 行 · 订单禁止退款")
    d.update(title="订单退费",precondition="有订单",steps=[dict(step="申请退款",expected="拒绝")])
    new.update(title="订单退费",precondition="有订单",steps=[dict(step="申请退款",expected="订单允许退款")])
    original=deepcopy(d)
    calls=simulate(monkeypatch,new,first=["应明确订单退款结果"])
    result=sr.review(None,job,[p],[d])
    assert [k for k,_ in calls]==["review","repair"]
    assert d==original and result["status"]=="attention"


def test_repair_must_not_bypass_exact_single_expected_rule(data,monkeypatch):
    job,docs,p,d,new=data
    docs["doc:1"]["text"]="查询订单，展示订单状态。"
    p.update(point="查询订单并展示订单状态",source="需求 · 第 1 行 · 查询订单，展示订单状态",
             operation="查询订单",expected="展示订单状态")
    d.update(title="查询订单",precondition="有订单",steps=[dict(step="查询订单",expected="正常",level=0)])
    new.update(title="查询订单",precondition="有订单",steps=[dict(step="查询订单",expected="展示订单状态和金额")])
    original=deepcopy(d)
    calls=simulate(monkeypatch,new,first=["应明确订单结果"])
    result=sr.review(None,job,[p],[d])
    assert d==original and result["status"]=="attention" and not result["fixed"]


@pytest.mark.parametrize("text",["密钥明文回显为输入值","要求用户提供真实密钥","获取客户客户端口令明文"])
def test_repair_must_not_request_sensitive_values(data,monkeypatch,text):
    job,docs,p,d,new=data
    new.update(precondition=text)
    original=deepcopy(d)
    calls=simulate(monkeypatch,new)
    result=sr.review(None,job,[p],[d])
    assert [k for k,_ in calls]==["review","repair"] and d==original and result["status"]=="attention"


@pytest.mark.parametrize("expected",["Permission 为 Mail.Read","Permission 为 Mail.Send，并增加管理员授权","Permission 为 Mail.Send，或由系统随机分配"])
def test_same_field_cannot_acquire_another_rule(data,monkeypatch,expected):
    job,docs,p,d,new=data
    original=deepcopy(d)
    new["steps"][0]["expected"]=expected
    calls=simulate(monkeypatch,new)
    result=sr.review(None,job,[p],[d])
    assert [k for k,_ in calls]==["review","repair"] and d==original and result["status"]=="attention"


@pytest.mark.parametrize("shared,allowed",[
    ("所有草稿均缺少页面保存依据",True),("跨草稿权限规则有冲突",False)])
def test_shared_findings_remain_pending_without_blocking_unrelated_corrections(
        data,monkeypatch,shared,allowed):
    job,docs,p,d,new=data
    calls=[]
    def ask(task,payload):
        calls.append(task)
        if len(calls)==1:
            return dict(results=[dict(draft_id="dd",issues=["页面路径缺少依据"])],issues=[shared])
        if task=="repair":
            return dict(repairs=[new])
        return dict(results=[dict(draft_id="dd",issues=[])])
    monkeypatch.setattr(qa_model,"ask",ask)
    result=sr.review(None,job,[p],[d])
    assert result["fixed"]==int(allowed) and result["status"]=="attention"
    assert dict(draft_id="",message=shared) in result["issues"] and result["issues"][0] in result["initial_issues"]
    if allowed:
        assert calls==["review","repair","review"] and len(result["issues"])==1
    else:
        assert calls==["review"]


@pytest.mark.parametrize("expected,accepted",[
    ("Value 的受控校验结果与对应环境的授权测试凭据匹配", True),
    ("Value 需要匹配授权测试凭据 3 次", False),
    ("Value 需要匹配授权测试凭据【已脱敏密钥3】",False)])
def test_mask_index_is_not_an_expected_business_number(data,monkeypatch,expected,accepted):
    job,docs,p,d,new=data
    src="| Value | 【已脱敏密钥3】 |"
    docs["doc:1"]["text"]=src
    p.update(point="核对客户端密钥 Value 的配置",source="需求 · 第 1 行 · "+src)
    new.update(title="核对 Value",precondition="具备授权环境的受控校验权限",
               steps=[dict(step="核对 Value 的受控校验结果",expected=expected)])
    calls=simulate(monkeypatch,new)
    result=sr.review(None,job,[p],[d])
    assert result["fixed"]==int(accepted) and result["repair_attempted"]==1
    assert len(calls)==(3 if accepted else 2)


@pytest.mark.parametrize("mode,reason",[
    ("no_proposal","模型未提出修订"),("unavailable","修订结果不可用"),("format","草稿结构不符合要求"),
    ("name","预期缺少来源字段或取值"),("number","修订包含无依据数字"),("ui","修订仍包含无依据的交互"),
    ("followup","未通过独立复核"),("done",None)])
def test_skipped_reasons_have_no_model_or_source_content(data,monkeypatch,mode,reason):
    job,docs,p,d,new=data
    if mode=="no_proposal": new=[]
    elif mode=="unavailable": new=None
    elif mode=="format": new["arbitrary"]="extra"
    elif mode=="name": new["steps"][0]["expected"]="Permission 为 Mail.Read"
    elif mode=="number": new["precondition"]="核对需求 #123456 中的授权依据"
    elif mode=="ui": new["steps"][0]["step"]="点击按钮查看 Permission"
    simulate(monkeypatch,new,after="finding" if mode=="followup" else "pass")
    result=sr.review(None,job,[p],[d])
    assert result["repair_skipped"] == ([dict(draft_id="dd",reason=reason)] if reason else [])


@pytest.mark.parametrize("step,expected,problem",[
    ("核对授权基准","Client ID 预期显示为【已脱敏标识1】",True),
    ("核对两环境","UAT Client ID 为【已脱敏标识1】，Prod Client ID 为【已脱敏标识5】",True),
    ("填写【已脱敏密钥3】","与授权结果一致",True),
    ("核对授权基准","按授权比对结果核对 Client ID，禁止显示【已脱敏标识1】",False),
    ("核对授权基准","Client ID 与受控环境的对应基准一致",False)])
def test_local_mask_guard(step,expected,problem):
    d = dict(title="核对凭据", steps=[dict(step=step,expected=expected)])
    assert any("脱敏占位符" in v for v in sr._local(d, [])) is problem
