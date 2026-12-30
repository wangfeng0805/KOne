"""Synthetic QA history for the isolated demo, with real case, plan and draft links."""
from datetime import datetime, time, timedelta
from uuid import uuid4

from ..ai_platform import work_report, workforce
from ..models import (Assignment, CaseHistory, CaseReview, CaseReviewComment, CaseReviewItem, DraftReceipt,
                      Feedback, Operation, TestExecutionLog, TestPlan, TestPlanCase, WorkEvent)
from ..services import cases, jobs, test_plans


# Each row has a reproducible setup, operation, check, and an independent execution outcome.
_SEATS = [
    ("锁座", "单座锁定后倒计时", "场次可售，A01 空闲", "选中 A01 并提交锁座", "A01 进入锁定态，倒计时从 05:00 开始", "passed"),
    ("锁座", "两个账号争抢同一座位", "甲乙账号均已打开余票页", "同时提交 A02，记录两端订单号", "仅一人锁座成功，另一人刷新后无法选中 A02", "passed"),
    ("释放", "满五分钟自动释放", "已锁定 B01 且未付款", "推进服务端时钟到锁座后第 300 秒，再由其他账号选座", "原锁失效，其他账号可以锁定 B01", "failed"),
    ("支付", "支付成功后不再释放", "已锁定 B02 并进入收银台", "在剩余 10 秒时支付成功，等待原定超时时刻", "订单已支付，B02 保持已售", "blocked"),
    ("释放", "提前取消立即归还库存", "已锁定 C01 和 C02", "取消待支付订单并重新查询", "两个座位均可再次选择，可售数增加 2", "passed"),
    ("异常", "断网恢复后不重置计时", "已锁定 C03 一分钟", "断网 30 秒后恢复连接，刷新订单", "倒计时约剩 3 分 30 秒，未重新锁座", "unexecuted"),
    ("支付", "重复支付通知不重复出票", "订单已成功出票", "将同一笔支付成功通知再次发送两次", "订单仍只有一组票号，库存不再扣减", "passed"),
    ("释放", "未到五分钟仍持有锁", "账号甲已锁定 D01", "在第 299 秒用乙账号选 D01", "乙无法锁定，甲的锁仍有效", "unexecuted"),
]
_COUPONS = [
    ("退券", "有效期内整单退款", "已核销一张距到期 7 天的消费券", "完成整单退款并打开券包", "原券恢复可用，原到期时间保持不变", "passed"),
    ("退券", "部分退款不自动退券", "两件商品共用同一张券", "仅退其中一件并等待退款成功", "原券仍为已核销，券包无新增可用券", "passed"),
    ("有效期", "整单退款时原券已到期", "付款时券有效，退款前已过期", "完成整单退款，核对券包状态", "没有新增可用券，原券不可再次使用", "passed"),
    ("回调", "同一退款通知重复到达", "使用有效券的订单已整单退款", "重放两次同一退款流水的成功通知", "原券仅恢复一次，券包中可用数量不变", "passed"),
    ("回调", "退款仍在处理中", "退款单处于处理中", "查询券包并尝试再次使用原券", "退款成功前原券不可用", "passed"),
    ("退券", "退款失败后重新申请", "整单退款首次失败，券仍有效", "重新发起整单退款并确认成功", "失败阶段不退券，成功后仅恢复一张", "passed"),
    ("权限", "他人无法使用已退回券", "会员甲整单退款后券已恢复", "会员乙使用甲的券编号下单", "下单被拒绝，甲的券状态未变", "passed"),
    ("有效期", "退券后到期", "已退回一张今日到期券", "跨过有效期截止时间，再进入结算页", "过期券不可勾选，订单不抵扣", "unexecuted"),
]


def _cases(db, library, product, module, code, version, project, rows, today):
    result = []
    for n, (menu, title, setup, action, expected, _) in enumerate(rows):
        step = dict(step=action, expected=expected)
        if n == 0:
            step["expected_overrides"] = [dict(environment="UAT", expected=expected + "，验收端显示演示环境标识")]
        data = dict(library_id=library.id, product=product, module_name=module, menu_l1=menu,
                    menu_l2="边界校验" if menu in ("释放", "有效期") else "状态校验",
                    title=title, precondition=setup, steps=[step], version=version,
                    requirement_ids=f"#{code}", projects=[project], environments=["UAT", "SIT"],
                    tags=["核心回归" if n < 5 else "专项回归", menu], stage="功能测试阶段",
                    priority=1 if n < 5 else 2)
        case = cases.create_case(db, data, "qa", source="ai" if n < 2 else "manual")
        # One unexecuted legacy case per product makes the freshness check actionable.
        age = 150 if n == len(rows) - 1 else 7
        case.created_at = case.updated_at = datetime.combine(today - timedelta(days=age), time(10, n))
        result.append(case)
    cases.update_case(db, result[0], {"precondition": rows[0][2] + "，已记录操作前的状态"},
                      "qa", "补充比对基线，便于执行后核对")
    result[0].updated_at = result[0].created_at + timedelta(days=1)
    db.flush()
    for case in result:
        for change in db.query(CaseHistory).filter_by(case_id=case.id):
            change.changed_at = case.created_at if change.revision == 1 else case.updated_at
    return result


def _plan(db, seed_cases, results, today, *, previous=False):
    first = seed_cases[0]
    customer, project = first.projects[0].split("/", 1)
    environment = "SIT" if previous else "UAT"
    start = today - timedelta(days=4 if previous else 2)
    end = today + timedelta(days=-3 if previous else 2)
    name = "冒烟验证" if previous else "上线回归"
    stamp = datetime.combine(start, time(9))
    plan = TestPlan(library_id=first.library_id, name=f"{first.product} · {name}（{environment}）",
                    version=first.version, product=first.product, customer=customer,
                    project=customer + "/" + project, environment=environment, owner="qa",
                    start_date=start.isoformat(), end_date=end.isoformat(), created_by="qa",
                    description=f"核对{first.module_name}的状态变化与边界条件，失败时保留实际结果。",
                    status="completed" if previous else "active", created_at=stamp, updated_at=stamp)
    db.add(plan)
    db.flush()
    for i, (case, status) in enumerate(zip(seed_cases, results, strict=True)):
        who = "admin" if i == 1 else "qa"
        row = TestPlanCase(plan_id=plan.id, case_id=case.id, case_revision=case.revision,
                           assignee=who, exec_status=status, added_by="qa", added_at=stamp)
        db.add(row)
        db.flush()
        if status == "unexecuted":
            continue
        actual = {"failed": "锁座满 300 秒后仍不可选，第 315 秒才释放。",
                  "blocked": "支付沙箱回调未到达，等待恢复后再执行。"}.get(status, "状态与预期一致。")
        at = stamp + timedelta(hours=1, minutes=i * 12)
        row.actual_result, row.executed_by, row.executed_at, row.execution_count = actual, who, at, 1
        db.add(TestExecutionLog(plan_id=plan.id, plan_case_id=row.id, case_id=case.id,
                                **test_plans._execution_source(plan, case), case_revision=case.revision,
                                exec_status=status, actual_result=actual, executed_by=who, executed_at=at,
                                expectation_snapshot=test_plans._snapshot(plan, case, None)))
        plan.updated_at = at
    return plan


def _review(db, seed_cases, today, question, reply):
    first = seed_cases[0]
    review = CaseReview(library_id=first.library_id, title=f"{first.product} · {first.module_name}回归评审",
                        description="优先核对边界条件与异常恢复，逐条填写评审结论。",
                        reviewers=["qa", "admin"], created_by="admin", status="in_progress",
                        due_date=(today + timedelta(days=1)).isoformat())
    db.add(review)
    db.flush()
    for case in seed_cases[:4]:
        item = CaseReviewItem(review_id=review.id, case_id=case.id, initial_revision=case.revision,
                              reviewed_revision=case.revision)
        db.add(item)
        db.flush()
        if case is not seed_cases[2]:
            continue
        at = datetime.now()
        item.review_status, item.conclusion = "changes_requested", question
        item.decided_at, item.decided_by = at, "admin"
        item.decisions = {"admin": dict(status=item.review_status, conclusion=question,
                                        revision=case.revision, at=at.isoformat())}
        ref = dict(review_id=review.id, case_id=case.id, item_id=item.id, target_field="expected",
                   step_index=0, target_snapshot="预期：" + case.steps[0]["expected"])
        comment = CaseReviewComment(**ref, author="admin", content=question)
        db.add(comment)
        db.flush()
        db.add(CaseReviewComment(**ref, author="qa", content=reply, parent_id=comment.id))


def _delegate_snapshot(db, job, code, today, draft_count):
    """Persist a finished worker handoff. No queue ticket or model call is needed."""
    worker = workforce.list_workers(db, job.owner)[0]
    job.state["delegation"] = dict(
        employee="kasiqa", worker_id=worker["id"], requested_worker_id=None, priority=1,
        library_id=job.state["library_id"], note="请核对锁座超时和重复提交时的表现。",
        url=str(code), include_tasks=True, sources=["database"], reason="已保留复用用例，请审核剩余的锁座异常场景。",
    )
    jobs.save(job)
    # SQLite stores assignment and operation timestamps in UTC. The simulated
    # analysis starts at 08:58 Beijing time, after the worker picks up the job.
    at = datetime.combine(today, time(0, 57))
    db.add(Assignment(job_id=job.id, worker_id=worker["id"], actor=job.owner, role="kasiqa", assigned_at=at))
    db.add(Operation(actor=job.owner, action="委派测试任务", target=job.id,
                     detail=f"禅道 #{code} · 小卡", created_at=at))
    db.add(Operation(actor=job.owner, action="提交需求分析", target=job.id,
                     detail=work_report.DELEGATED_ANALYSIS, created_at=at + timedelta(minutes=1)))
    for kind, amount in (("generated", draft_count), ("reused", 1)):
        db.add(WorkEvent(actor=job.owner, day=today, kind="delegated." + kind, amount=amount,
                         job_id=job.id, worker_id=worker["id"]))


def _conversation(db, owner, accepted, reused, code, title, next_draft, today):
    """Use native cards so a presenter can inspect coverage and accept a pending draft."""
    meta = dict(requirement_ids=f"#{code}", version=accepted.version)
    story = dict(id=code, title=title, product=accepted.product, module=accepted.module_name,
                 pri=1, status="激活", stage="测试中")
    # Offline snapshots contain no links to real tickets or credentials.
    description = "。".join(c.steps[0]["expected"] for c in (accepted, reused))
    if next_draft:
        description += "。" + next_draft[1]
    sources = [dict(title=f"{title} · 验收标准", source_type="prd", type_label="演示 PRD",
                    status="ok", chars=len(description), message=description)]
    tasks = [dict(id=code * 10 + 1, name=title + "接口联调", status="已完成", assignedTo="dev", type="开发"),
             dict(id=code * 10 + 2, name="边界与异常回归", status="进行中", assignedTo="qa", type="测试")]
    job = jobs.story_job(db, owner, dict(story=story, base_url="", sources=sources, tasks=tasks,
                                         attachment_ids=[], meta=meta))
    jobs.card_of(job, "zentao_story")["_phase"] = "done"
    hierarchy = dict(product=accepted.product, module_name=accepted.module_name)
    job.state.update(library_id=accepted.library_id, project=accepted.projects[0], message=description,
                     confirmed=dict(hierarchy=hierarchy, meta=meta), stage="confirm_coverage")
    draft = dict(cases.snapshot_case(accepted), draft_id=uuid4().hex, point_ids=["T01"],
                 accepted_case_id=accepted.id)
    drafts = [draft]
    if next_draft:
        action, expected = next_draft
        drafts.append(dict(hierarchy, **meta, title=action, precondition=accepted.precondition,
                           steps=[dict(step=action, expected=expected)], priority=2, case_type="功能测试",
                           stage="功能测试阶段", projects=accepted.projects, menu_l1="异常", menu_l2="恢复校验",
                           draft_id=uuid4().hex, point_ids=["T03"]))
    points = []
    for i, case in enumerate([draft, cases.snapshot_case(reused), *drafts[1:]], 1):
        row = dict(id=f"T{i:02}", rule_id=f"R{i}", dimension="边界值" if i == 2 else "功能",
                   point=case["title"], source=f"模拟需求 #{code} · {case['steps'][0]['expected']}",
                   business_object=accepted.module_name, precondition=case["precondition"],
                   operation=case["steps"][0]["step"], expected=case["steps"][0]["expected"],
                   action="复用" if i == 2 else "新增", selected=True, unclear=False,
                   candidates=[], case_ids=[], references=[], suggestions=[], evidence_ids=[])
        if i == 2:
            ref = dict(id=reused.id, revision=reused.revision, title=reused.title)
            candidate = dict(ref, action="复用", reason="操作条件与预期一致，可直接回归",
                             module_path=f"{reused.product} / {reused.module_name} / {reused.menu_l1}",
                             projects=reused.projects, version=reused.version, precondition=reused.precondition,
                             steps=reused.steps)
            row.update(case_id=reused.id, case_ids=[reused.id], references=[ref], candidates=[candidate])
        points.append(row)
    jobs.append(job, "请根据演示需求整理测试点，并标出可以复用的用例。", role="user")
    jobs.append(job, f"共 {len(points)} 个测试点，已关联 1 条历史用例。",
                [dict(type="coverage", items=points, revision=1, _submitted=True)])
    jobs.append(job, "确认测试范围，生成草稿。", role="user")
    jobs.append(job, "已有 1 条草稿入库。" + ("请审核剩余草稿。" if next_draft else "本轮审核完成。"),
                [dict(type="case_drafts", items=drafts)])
    job.status = "partial" if next_draft else "completed"
    if next_draft:
        _delegate_snapshot(db, job, code, today, len(drafts))
    else:
        job.rating, job.rating_comment = 4, "已区分整单和部分退款，建议增加跨日验证。"
    db.flush()
    db.add(DraftReceipt(job_id=job.id, draft_id=draft["draft_id"], case_id=accepted.id))
    db.add(Feedback(job_id=job.id, draft_id=draft["draft_id"], actor=owner,
                    decision="accepted", case_id=accepted.id, fields=[]))


def seed(db, users, library, today):
    plans = []
    for code, product, module, version, project, rows, question, reply in (
        (8601, "星港票务", "在线选座", "V3.2.0", "星光剧院/星光剧院票务升级", _SEATS,
         "请明确到期判定用哪个时钟。", "会补充服务端时间与倒计时截图的比对步骤。"),
        (8602, "青禾会员", "消费券", "V2.6.0", "青禾商场/青禾商场会员改造", _COUPONS,
         "请注明原券的到期时刻。", "会补充退款发起和退款到账两个时间点。"),
    ):
        items = _cases(db, library, product, module, code, version, project, rows, today)
        if code == 8601:
            _plan(db, items[:3], ["passed"] * 3, today, previous=True)
        plans.append(_plan(db, items, [row[-1] for row in rows], today))
        _review(db, items, today, question, reply)
        for index, role in enumerate(("qa", "admin")):
            pending = [("锁座后切换设备重新打开订单", "原锁座到期时间不变，不产生第二笔订单"),
                       ("模拟锁座成功响应丢失后重试", "同一请求仅生成一条有效锁座记录")][index]
            _conversation(db, users[role].username, items[index], items[2], code,
                          "选座锁座与超时释放" if code == 8601 else "会员消费券与退款退券",
                          pending if code == 8601 else None, today)
    db.flush()
    return plans
