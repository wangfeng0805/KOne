"""测试计划引用与独立执行结果（张晶雅-1）、多维执行统计（张晶雅-2）、
用例库在线评审（魏梦-2）与用例活性监测自动复核提醒（代保络-2）隔离回归测试。
"""
from datetime import datetime, timedelta

import pytest

from test_core import add_tester, client
from app.db import SessionLocal
from app.models import (
    CaseFreshnessCheck,
    CaseReview,
    CaseReviewComment,
    CaseReviewItem,
    Profile,
    TestCase as Case,
    TestExecutionLog,
    TestPlan,
    TestPlanCase,
    User,
    UserRequirement,
)
from app.services.auth import create_token, hash_password


@pytest.fixture(autouse=True)
def isolate_testing_governance(client):
    with SessionLocal() as db:
        before_cases = {cid for (cid,) in db.query(Case.id)}
        before_plans = {pid for (pid,) in db.query(TestPlan.id)}
        before_revs = {rid for (rid,) in db.query(CaseReview.id)}
        before_reqs = {(r.library_id, r.external) for r in db.query(UserRequirement.library_id, UserRequirement.external)}
    yield
    with SessionLocal() as db:
        new_plans = [pid for (pid,) in db.query(TestPlan.id) if pid not in before_plans]
        if new_plans:
            db.query(TestExecutionLog).filter(TestExecutionLog.plan_id.in_(new_plans)).delete(synchronize_session=False)
            db.query(TestPlanCase).filter(TestPlanCase.plan_id.in_(new_plans)).delete(synchronize_session=False)
            db.query(TestPlan).filter(TestPlan.id.in_(new_plans)).delete(synchronize_session=False)
        new_revs = [rid for (rid,) in db.query(CaseReview.id) if rid not in before_revs]
        if new_revs:
            db.query(CaseReviewComment).filter(CaseReviewComment.review_id.in_(new_revs)).delete(synchronize_session=False)
            db.query(CaseReviewItem).filter(CaseReviewItem.review_id.in_(new_revs)).delete(synchronize_session=False)
            db.query(CaseReview).filter(CaseReview.id.in_(new_revs)).delete(synchronize_session=False)
        new_cases = [cid for (cid,) in db.query(Case.id) if cid not in before_cases]
        if new_cases:
            db.query(CaseFreshnessCheck).filter(CaseFreshnessCheck.case_id.in_(new_cases)).delete(synchronize_session=False)
            db.query(TestExecutionLog).filter(TestExecutionLog.case_id.in_(new_cases)).delete(synchronize_session=False)
            db.query(TestPlanCase).filter(TestPlanCase.case_id.in_(new_cases)).delete(synchronize_session=False)
            db.query(Case).filter(Case.id.in_(new_cases)).delete(synchronize_session=False)
        for lib_id, ext_id in list(db.query(UserRequirement.library_id, UserRequirement.external).all()):
            if (lib_id, ext_id) not in before_reqs:
                db.query(UserRequirement).filter_by(library_id=lib_id, external=ext_id).delete(synchronize_session=False)
        for u in db.query(User).filter(User.username.in_(["qa_reviewer2", "product_only_gov"])).all():
            db.query(Profile).filter_by(user_id=u.id).delete(synchronize_session=False)
            db.delete(u)
        db.commit()


def _create_case(client, title, product="会员卡", module_name="次卡", version="V3.1", req_ids=""):
    res = client.post("/api/cases", json={
        "library_id": 1,
        "product": product,
        "module_name": module_name,
        "menu_l1": "转赠",
        "menu_l2": "",
        "title": title,
        "precondition": "用户持有剩余3次的有效次卡",
        "steps": [
            {"step": "点击转赠并生成分享链接", "expected": "次卡状态变为转赠中，原核销码冻结"},
            {"step": "好友点击领取次卡", "expected": "好友账户新增3次卡，原持卡人不可核销"},
        ],
        "priority": 1,
        "version": version,
        "requirement_ids": req_ids,
    })
    assert res.status_code == 200, res.text
    return res.json()["id"]


def test_independent_plan_execution_and_multidimensional_stats(client):
    c1 = _create_case(client, "次卡单次转赠正常核销", product="会员卡", module_name="次卡", version="V3.1")
    c2 = _create_case(client, "阶梯退票扣除20%手续费", product="门票票务系统", module_name="退票", version="V3.1")

    with SessionLocal() as db:
        peer = User(username="qa_reviewer2", display_name="测试同事乙", password_hash=hash_password("pass1234"), role="member")
        add_tester(db, peer)
        db.commit()
        db.refresh(peer)
        peer_headers = {"Authorization": f"Bearer {create_token(peer)}"}

    # 计划 A（V3.1）引用 c1, c2
    p1_res = client.post("/api/test-plans", json={
        "library_id": 1,
        "name": "V3.1 核心回归计划",
        "version": "V3.1",
        "product": "会员卡",
        "case_ids": [c1, c2],
        "default_assignee": "admin",
    })
    assert p1_res.status_code == 201, p1_res.text
    plan_a = p1_res.json()["id"]

    # 计划 B（V3.2）同时引用同一条用例 c1
    p2_res = client.post("/api/test-plans", json={
        "library_id": 1,
        "name": "V3.2 跨系统冒烟计划",
        "version": "V3.2",
        "product": "会员卡",
        "case_ids": [c1],
        "default_assignee": "qa_reviewer2",
    })
    assert p2_res.status_code == 201
    plan_b = p2_res.json()["id"]

    # 在计划 A 中标记 c1 通过、c2 阻塞
    r_a1 = client.put(f"/api/test-plans/{plan_a}/cases/{c1}/execute", json={
        "exec_status": "passed",
        "actual_result": "V3.1 环境验证通过",
    })
    assert r_a1.status_code == 200
    r_a2 = client.put(f"/api/test-plans/{plan_a}/cases/{c2}/execute", json={
        "exec_status": "blocked",
        "actual_result": "支付沙箱网关维护中",
        "assignee": "qa_reviewer2",
    }, headers=peer_headers)
    assert r_a2.status_code == 200

    # 在计划 B 中标记同一条 c1 为失败并关联 Bug
    r_b1 = client.put(f"/api/test-plans/{plan_b}/cases/{c1}/execute", json={
        "exec_status": "failed",
        "bug_ids": "BUG-8801",
        "actual_result": "V3.2 新接口返回 500",
        "step_results": [{"index": 0, "status": "passed", "actual": ""}, {"index": 1, "status": "failed", "actual": "500"}],
    }, headers=peer_headers)
    assert r_b1.status_code == 200

    # 验证两个计划的执行结果完全独立互不污染
    detail_a = client.get(f"/api/test-plans/{plan_a}").json()
    detail_b = client.get(f"/api/test-plans/{plan_b}").json()
    item_a_c1 = next(i for i in detail_a["items"] if i["case_id"] == c1)
    item_b_c1 = next(i for i in detail_b["items"] if i["case_id"] == c1)
    assert item_a_c1["exec_status"] == "passed" and item_a_c1["bug_ids"] == ""
    assert item_b_c1["exec_status"] == "failed" and item_b_c1["bug_ids"] == "BUG-8801"
    assert len(item_b_c1["step_results"]) == 2

    # 验证单条用例治理聚合接口与列表摘要徽标
    gov = client.get(f"/api/cases/{c1}/governance").json()
    assert len(gov["plans"]) == 2
    assert {p["exec_status"] for p in gov["plans"]} == {"passed", "failed"}
    assert len(gov["logs"]) == 2

    listed = client.get("/api/cases?library_id=1&size=20").json()["items"]
    c1_row = next(r for r in listed if r["id"] == c1)
    assert c1_row["exec_summary"]["plan_count"] == 2
    assert c1_row["exec_summary"]["execution_count"] == 2

    # 验证按版本、模块、执行人三维统计准确性（张晶雅-2）
    stats = client.get("/api/test-plans/stats?library_id=1").json()
    # Filter to our two plans via version checks so pre-existing data (if any) doesn't interfere
    v31 = next(v for v in stats["by_version"] if v["version"] == "V3.1")
    v32 = next(v for v in stats["by_version"] if v["version"] == "V3.2")
    assert v31["total"] == 2 and v31["executed"] == 2 and v31["unexecuted"] == 0
    assert v31["passed"] == 1 and v31["blocked"] == 1 and v31["pass_rate"] == 50.0 and v31["block_rate"] == 50.0
    assert v32["total"] == 1 and v32["failed"] == 1 and v32["fail_rate"] == 100.0

    stats_plan_a = client.get(f"/api/test-plans/stats?library_id=1&plan_id={plan_a}").json()
    assert stats_plan_a["summary"]["total"] == 2
    mod_labels = {m["module"]: m for m in stats_plan_a["by_module"]}
    assert mod_labels["会员卡 / 次卡"]["passed"] == 1
    assert mod_labels["门票票务系统 / 退票"]["blocked"] == 1
    exec_labels = {e["executor"]: e for e in stats_plan_a["by_executor"]}
    assert exec_labels["qa_reviewer2"]["blocked"] == 1


def test_online_case_review_comments_and_revision_lifecycle(client):
    cid = _create_case(client, "渠道分销优惠券叠加限制验证")
    with SessionLocal() as db:
        reviewer = User(username="qa_reviewer2", display_name="评审专家王工", password_hash=hash_password("pass1234"), role="member")
        add_tester(db, reviewer)
        db.commit()
        db.refresh(reviewer)
        rev_headers = {"Authorization": f"Bearer {create_token(reviewer)}"}

    # 1. 发起在线评审
    created = client.post("/api/case-reviews", json={
        "library_id": 1,
        "title": "营销渠道分销用例在线评审",
        "case_ids": [cid],
        "reviewers": ["qa_reviewer2"],
        "due_date": "2026-12-31",
    })
    assert created.status_code == 201, created.text
    rev_id = created.json()["id"]
    assert created.json()["status"] == "open"

    # 2. 针对第 2 步的「预期结果」发表精准评论，自动记录原文快照
    cm_res = client.post(f"/api/case-reviews/{rev_id}/cases/{cid}/comments", json={
        "content": "需补充优惠券已过期时的拦截提示文案",
        "target_field": "expected",
        "step_index": 1,
    }, headers=rev_headers)
    assert cm_res.status_code == 201, cm_res.text
    cm = cm_res.json()
    assert cm["target_label"] == "步骤 #2 · 预期结果"
    assert "不可核销" in cm["target_snapshot"]
    assert cm["resolution"] == "open"

    # 3. 作者回复该评论
    rep_res = client.post(f"/api/case-reviews/{rev_id}/cases/{cid}/comments", json={
        "content": "收到，马上在步骤 2 补充过期提示断言",
        "parent_id": cm["id"],
    })
    assert rep_res.status_code == 201

    # 4. 评审人提交「需修改」结论
    dec_res = client.put(f"/api/case-reviews/{rev_id}/cases/{cid}/decision", json={
        "review_status": "changes_requested",
        "conclusion": "补充过期券异常提示后复审",
    }, headers=rev_headers)
    assert dec_res.status_code == 200
    assert dec_res.json()["items"][0]["review_status"] == "changes_requested"

    # 用例库列表应立即展示「需修改」徽标
    listed = client.get("/api/cases?library_id=1&size=20").json()["items"]
    badge = next(r for r in listed if r["id"] == cid)["review_badge"]
    assert badge["status"] == "changes_requested" and badge["status_label"] == "需修改"

    # 5. 作者编辑保存用例产生 R2 -> 评审项自动流转为「已修改待复审 (modified)」
    case_detail = client.get(f"/api/cases/{cid}").json()
    case_detail["steps"][1]["expected"] += "；若券已过期则提示「优惠券已失效」"
    upd = client.put(f"/api/cases/{cid}", json={
        "title": case_detail["title"],
        "product": case_detail["product"],
        "module_name": case_detail["module_name"],
        "menu_l1": case_detail["menu_l1"],
        "menu_l2": case_detail["menu_l2"],
        "precondition": case_detail["precondition"],
        "steps": case_detail["steps"],
        "case_type": case_detail["case_type"],
        "stage": case_detail["stage"],
        "priority": case_detail["priority"],
        "version": case_detail["version"],
        "expected_revision": case_detail["revision"],
    })
    assert upd.status_code == 200 and upd.json()["revision"] == 2

    after_edit = client.get(f"/api/case-reviews/{rev_id}").json()
    item_after = after_edit["items"][0]
    assert item_after["review_status"] == "modified"
    assert item_after["review_status_label"] == "已修改待复审"
    assert item_after["revision_changed"] is True
    assert len(item_after["comments"][0]["replies"]) == 1

    # 6. 标记评论已确认解决并提交「评审通过」，评审单自动变为「已完成」
    res_cm = client.patch(f"/api/case-reviews/comments/{cm['id']}", json={"resolution": "verified"}, headers=rev_headers)
    assert res_cm.status_code == 200 and res_cm.json()["resolved_revision"] == 2

    approve_res = client.put(f"/api/case-reviews/{rev_id}/cases/{cid}/decision", json={
        "review_status": "approved",
        "conclusion": "R2 修改完整，准予通过",
    }, headers=rev_headers)
    assert approve_res.status_code == 200
    assert approve_res.json()["status"] == "completed"
    assert client.get(f"/api/cases/{cid}").json()["reviewer"] == "qa_reviewer2"


def test_stale_case_detection_and_freshness_acknowledgment(client):
    c_never = _create_case(client, "历史遗留超期从未执行用例")
    c_old_exec = _create_case(client, "百日未执行低活用例")
    c_cancelled_req = _create_case(client, "关联已取消需求的待清理用例", req_ids="#99881")

    plan = client.post("/api/test-plans", json={
        "library_id": 1,
        "name": "历史归档计划",
        "case_ids": [c_old_exec],
    }).json()
    client.put(f"/api/test-plans/{plan['id']}/cases/{c_old_exec}/execute", json={"exec_status": "passed"})

    # 调整时间戳与关联禅道需求状态模拟真实超期与需求取消
    now = datetime.now()
    with SessionLocal() as db:
        row_never = db.get(Case, c_never)
        row_never.created_at = now - timedelta(days=120)

        row_old = db.get(Case, c_old_exec)
        row_old.created_at = now - timedelta(days=200)
        old_dt = now - timedelta(days=110)
        db.query(TestPlanCase).filter_by(case_id=c_old_exec).update({"executed_at": old_dt})
        db.query(TestExecutionLog).filter_by(case_id=c_old_exec).update({"executed_at": old_dt})

        db.add(UserRequirement(
            library_id=1,
            external="99881",
            title="旧版线下纸质代金券需求",
            status="closed",
            closed_reason="cancel",
            priority="2",
            url="https://example.org/story-view-99881.html",
            description="已取消需求描述",
            imported_at=now - timedelta(days=2),
        ))
        db.commit()

    stale = client.get("/api/case-governance/stale?library_id=1&inactive_days=90&min_executions=1").json()
    by_id = {it["case_id"]: it for it in stale["items"]}
    assert c_never in by_id and any(r["code"] == "never_executed" for r in by_id[c_never]["reasons"])
    assert c_old_exec in by_id and any(r["code"] == "long_unexecuted" for r in by_id[c_old_exec]["reasons"])
    assert c_cancelled_req in by_id and any(r["code"] == "req_cancelled" for r in by_id[c_cancelled_req]["reasons"])

    # 「确认仍有效」清除复核提醒，且不虚增用例修订号
    ack_keep = client.post("/api/case-governance/acknowledge", json={
        "library_id": 1,
        "case_ids": [c_never, c_cancelled_req],
        "action": "keep",
        "note": "年度大促回归仍需保留",
    })
    assert ack_keep.status_code == 200 and ack_keep.json()["processed"] == 2
    assert client.get(f"/api/cases/{c_never}").json()["revision"] == 1

    stale_after_keep = client.get("/api/case-governance/stale?library_id=1&inactive_days=90").json()
    remaining_ids = {it["case_id"] for it in stale_after_keep["items"]}
    assert c_never not in remaining_ids and c_cancelled_req not in remaining_ids
    assert c_old_exec in remaining_ids

    # 「批量标记废弃」将过期用例置为 deprecated 并生成可回退 operation_id
    ack_dep = client.post("/api/case-governance/acknowledge", json={
        "library_id": 1,
        "case_ids": [c_old_exec],
        "action": "deprecate",
        "note": "超过110天未用，归档废弃",
    })
    assert ack_dep.status_code == 200 and ack_dep.json()["operation_id"] is not None
    assert client.get(f"/api/cases/{c_old_exec}").json()["status"] == "deprecated"


def test_permissions_and_automation_boundary_preserved(client):
    # 通用用例执行保持禁用。次卡转赠试点只从执行中心发起（R-PLAN-05）。
    meta = client.get("/api/meta").json()
    assert meta["automation"]["enabled"] is False

    # 仅具备产品只读角色、无测试角色的账号禁止访问测试计划与在线评审接口
    with SessionLocal() as db:
        u = User(
            username="product_only_gov",
            display_name="仅产品角色",
            password_hash=hash_password("pass1234"),
            role="member",
        )
        db.add(u)
        db.flush()
        db.add(Profile(user_id=u.id, jobs=["product"]))
        db.commit()
        db.refresh(u)
        headers = {"Authorization": f"Bearer {create_token(u)}"}

    assert client.get("/api/test-plans", headers=headers).status_code == 403
    assert client.get("/api/case-reviews", headers=headers).status_code == 403
    assert client.get("/api/case-governance/stale", headers=headers).status_code == 403
