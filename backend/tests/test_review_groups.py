"""Grouping is a display projection. All original evidence and decisions survive."""
from copy import deepcopy
from uuid import uuid4

from test_core import add_tester, client
from app.ai_platform import work_report
from app.db import SessionLocal
from app.models import DraftReceipt, GenerationJob, User
from app.services.auth import create_token
from app.services.review_groups import groups


def issue(key, message):
    return dict(draft_id=key, message=message)


def test_related_evidence_keeps_members_and_order():
    issues = [
        issue("a", "步骤1-6的页面路径、保存按钮、成功提示及刷新后回显均无来源依据。"),
        issue("b", "前置条件称已获取测试值，但需求中为脱敏标识，需确认可用的实际测试数据。"),
        issue("b", "步骤4预期按既有方式回显含糊，未说明密钥是否明文回显或掩码。"),
        issue("c", "步骤3、4的保存按钮、成功提示及刷新后回显无来源依据。"),
        issue("c", "步骤1仅写给定的密钥值，未给出可执行的具体测试数据，需明确数据来源。"),
        issue("a", "Client Secret 通常不回显明文，需求未说明回显方式，需澄清。"),
        issue("a", "步骤1预期“展示项或录入项”含糊，需求未说明 Expires 是展示还是可录入。"),
        issue("b", "未说明该字段是否可编辑或由系统自动生成，需确认操作是否可执行。"),
        issue("", "授权是否跨门店？"),
        issue("", "授权是否跨门店？"),
    ]
    before = deepcopy(issues)
    rows = groups(issues)
    assert issues == before
    assert [r["indexes"] for r in rows] == [[0, 3], [1, 4], [2, 5], [6, 7], [8, 9]]
    assert [r["title"] for r in rows[:4]] == [
        "页面操作依据", "可用测试数据", "敏感信息回显", "字段能否编辑"]
    assert groups([]) == []


def test_keep_unrelated_questions_and_numeric_conflicts_separate():
    rows = groups([
        issue("a", "第 1 步 · 请核实预期数值 0.01 的规则依据"),
        issue("b", "第 1 步 · 请核实预期数值 0.02 的规则依据"),
        issue("c", "页面输入后优惠金额不一致"),
        issue("d", "配置保存后金额与页面不一致"),
        issue("e", "缺少测试数据"),
        issue("f", "测试数据的有效期未规定"),
        issue("g", "第 3 步 · 缺少操作，请注明操作对象"),
        issue("h", "第 5 步 · 缺少操作，请注明操作对象"),
    ])
    assert [row["indexes"] for row in rows] == [[0], [1], [2], [3], [4], [5], [6, 7]]


def test_flags_for_interface_assumptions_and_unusable_data():
    rows = groups([
        issue("a", "原文未说明草稿中的页面或交互方式，请核对配置入口和预期"),
        issue("b", "操作依赖后台管理界面，需求没有描述该功能"),
        issue("c", "步骤中假定存在配置页和输入框，原文未提及"),
        issue("d", "步骤2把脱敏占位符作为真实输入，缺少测试凭据"),
        issue("e", "脱敏测试数据不能作为实际录入值"),
    ])
    assert [row["indexes"] for row in rows] == [[0, 1, 2], [3, 4]]


def test_paraphrases_keep_independent_data_permission_and_display_risks():
    issues = [
        issue("", "各草稿均使用脱敏后的测试值，但脱敏值不可直接使用。"),
        issue("a", "步骤1填写「已脱敏密钥」，遮蔽值不可直接输入。需提供授权来源，且不得回显真实密钥。"),
        issue("b", "脱敏标识不能直接录入，请补充授权环境字段映射。"),
        issue("c", "预期成功录入，未说明密钥是否遮蔽显示及如何观察。"),
        issue("d", "预期要求回显密钥，需核对掩码。"),
        issue("e", "引入页面路径、保存按钮，来源仅列出字段，未证明这些交互存在。"),
        issue("f", "未证明名称可录入、保存及回显，步骤2保存后回显预期缺乏依据。"),
        issue("g", "前置条件中的页面路径和查看权限无来源依据。"),
        issue("h", "页面路径及权限未证明，需核对权限配置。"),
        issue("i", "来源仅列出 Client Secret (Expires)，未证明存在可录入或展示的字段，刷新回显缺乏依据。"),
        issue("j", "需求未说明日期是配置项还是仅记录信息。"),
        issue("k", "第 1 步 · 请核实预期数值 0.5 的规则依据"),
        issue("l", "第 3 步 · 请核实预期数值 0.5 的规则依据"),
        issue("m", "第 3 步 · 请核实预期数值 0.7 的规则依据"),
    ]
    rows = groups(issues)
    assert [r["title"] for r in rows] == ["可用测试数据", "敏感信息回显", "页面操作依据", "入口与访问权限",
                                            "字段能否编辑", "预期数值依据", "预期数值依据"]
    assert [r["indexes"] for r in rows] == [[0, 1, 2], [3, 4], [5, 6], [7, 8], [9, 10], [11, 12], [13]]
    assert sorted(i for g in rows for i in g["indexes"]) == list(range(len(issues)))


def test_legacy_report_rolls_up_warnings_without_leaking_details_or_acknowledging(client):
    key = uuid4().hex
    with SessionLocal() as db:
        user = User(username=uuid4().hex, password_hash="unused")
        add_tester(db, user)
        db.flush()
        headers = {"Authorization": "Bearer " + create_token(user)}
        employee = work_report.list_workers(db, user.username)[0]
        review = dict(status="attention", checked=2, fixed=0, model_available=True, acknowledged=False,
                      issues=[issue("a", "保存按钮无来源依据"), issue("b", "页面路径缺少依据"),
                              issue("a", "另需确认仅限人工查看的退款说明")])
        card = dict(type="case_drafts", items=[dict(draft_id="a"), dict(draft_id="b")], self_review=review)
        db.add(GenerationJob(id=key, owner=user.username, title="委派", status="drafts", state={
            "delegation": dict(employee="kasiqa", worker_id=employee["id"], reason="自检发现 3 个问题"),
            "messages": [{"cards": [card]}]}))
        db.commit()
    def get():
        report = client.get("/api/platform/work-report", headers=headers).json()["delegated"]
        row, = report["tasks"]
        assert row == report["workers"][0]["tasks"][0]
        assert row["reviews"] == 2
        assert "仅限人工查看" not in str(report)
        return row
    row = get()
    assert row["self_review"]["issue_count"] == 3
    assert row["self_review"]["group_count"] == 2
    assert "页面操作依据" in row["reason"]
    assert "3 个问题" not in row["reason"]
    detail = client.get(f"/api/jobs/{key}", headers=headers).json()
    card = detail["messages"][0]["cards"][0]
    assert card["self_review"]["groups"] == groups(review["issues"])
    assert card["self_review"]["issues"] == review["issues"]
    with SessionLocal() as db:
        stored = db.get(GenerationJob, key).state["messages"][0]["cards"][0]["self_review"]
        assert stored == review
    assert client.post(f"/api/jobs/{key}/review-ack", headers=headers, json={}).is_success
    ack = get()
    assert ack["self_review"]["acknowledged"] and not ack["reason"]
    with SessionLocal() as db:
        assert not db.query(DraftReceipt).filter_by(job_id=key).count()


def test_normal_echo_is_separate_from_secret_and_other_issues():
    result = groups([issue("a","预期中回显行为未在需求中明确"),
                     issue("b","未说明回显密码是否允许"),
                     issue("c","缺少回显依据"),
                     issue("d","请确认业务规则")])
    assert result == [dict(title="普通字段回显依据",indexes=[0,2]),
                      dict(title="敏感信息回显",indexes=[1]),dict(title="其他核对项",indexes=[3])]
