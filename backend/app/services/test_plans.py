"""测试计划管理、独立执行结果记录与多维统计看板服务。

满足核心需求：
1. 同一条用例可被多个测试计划引用，各计划执行结果、执行人、关联缺陷完全独立；
2. 按版本、模块、执行人统计用例总数、已执行数、未执行数、通过率、失败率及阻塞情况。
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..models import (
    EXEC_STATUSES,
    PLAN_STATUSES,
    Library,
    TestCase,
    TestExecutionLog,
    TestPlan,
    TestPlanCase,
)
from . import case_steps, credential_guard, expectations, scope
from .audit import record
from .modules import module_paths, split_hierarchy, subtree_ids


def _metrics_bucket() -> dict:
    return {
        "total": 0,
        "executed": 0,
        "unexecuted": 0,
        "passed": 0,
        "failed": 0,
        "blocked": 0,
        "skipped": 0,
    }


def _finalize_metrics(b: dict) -> dict:
    total = b["total"]
    executed = b["passed"] + b["failed"] + b["blocked"] + b["skipped"]
    unexecuted = total - executed
    b["executed"] = executed
    b["unexecuted"] = unexecuted
    b["pass_rate"] = round(b["passed"] * 100.0 / total, 1) if total else 0.0
    b["exec_pass_rate"] = round(b["passed"] * 100.0 / executed, 1) if executed else 0.0
    b["fail_rate"] = round(b["failed"] * 100.0 / total, 1) if total else 0.0
    b["block_rate"] = round(b["blocked"] * 100.0 / total, 1) if total else 0.0
    b["progress_rate"] = round(executed * 100.0 / total, 1) if total else 0.0
    return b


def _add_status(b: dict, status: str) -> None:
    st = status if status in EXEC_STATUSES else "unexecuted"
    b["total"] += 1
    if st in b and st != "unexecuted":
        b[st] += 1


def _context(plan):
    customer, project, environment = expectations.context(plan.customer, plan.project, plan.environment)
    return dict(customer=customer, project=project, environment=environment)


def _set_context(plan, customer, project, environment):
    # Project names predate override rules and may be longer than a rule key.
    try:
        if "/" in customer or customer in ("*", "?") or (project and not all(p.strip() for p in project.split("/"))):
            raise ValueError("请填写客户名称和项目名称，或在关联项目中填写客户/项目")
        if customer:
            scope.normalize([customer])
        if environment:
            expectations.normalize_environments([environment])
        customer, project, environment = expectations.context(customer, project, environment)
        if len(project) > 128 or len(customer) > 96:
            raise ValueError("客户或完整项目名称过长")
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    plan.customer, plan.project, plan.environment = customer, project, environment


def _expectation_key(plan, case):
    # A result must refer to the revision and plan scope shown in the drawer.
    return json.dumps([case.revision, *_context(plan).values()], ensure_ascii=False)


def _execution_steps(plan, case):
    return expectations.resolve_steps(case_steps.read_steps(case.steps, case.id), **_context(plan))


def _snapshot(plan, case, key):
    if not expectations.applicable(case, **_context(plan)):
        raise HTTPException(409, f"用例 #{case.id} 不适用于本计划，请核对客户、项目和环境")
    if key is not None and key != _expectation_key(plan, case):
        raise HTTPException(409, "计划范围或用例版本已变化，请刷新并重新核对预期")
    credential_guard.check_cases([case])
    return dict(**_context(plan), steps=_execution_steps(plan, case))


def _execution_source(plan: TestPlan, case: TestCase) -> dict:
    return {
        "source_plan_id": plan.id, "plan_name": plan.name,
        "version": plan.version.strip() or case.version.strip() or "未指定版本",
    }


def _plan_dict(plan: TestPlan, metrics: dict) -> dict:
    return {
        "id": plan.id,
        "library_id": plan.library_id,
        "name": plan.name,
        "version": plan.version,
        "product": plan.product,
        **_context(plan),
        "owner": plan.owner,
        "status": plan.status,
        "status_label": PLAN_STATUSES.get(plan.status, plan.status),
        "description": plan.description,
        "start_date": plan.start_date,
        "end_date": plan.end_date,
        "created_by": plan.created_by,
        "created_at": plan.created_at.isoformat() if plan.created_at else None,
        "updated_at": plan.updated_at.isoformat() if plan.updated_at else None,
        "metrics": metrics,
    }


def _load_plan(db: Session, plan_id: int, *, lock: bool = False) -> TestPlan:
    plan = db.get(TestPlan, plan_id, with_for_update=lock)
    if not plan:
        raise HTTPException(404, "测试计划不存在")
    return plan


def plan_case_counts(db: Session, plan_ids: list[int]) -> dict[int, dict]:
    """Count current, non-deleted cases once per plan for QA and delivery views."""
    buckets: dict[int, dict] = {pid: _metrics_bucket() for pid in plan_ids}
    if plan_ids:
        rows = (
            db.query(TestPlanCase.plan_id, TestPlanCase.exec_status, func.count(TestPlanCase.id))
            .join(TestCase, TestCase.id == TestPlanCase.case_id)
            .filter(TestPlanCase.plan_id.in_(plan_ids), TestCase.status != "deleted")
            .group_by(TestPlanCase.plan_id, TestPlanCase.exec_status)
            .all()
        )
        for pid, st, cnt in rows:
            b = buckets[pid]
            st_key = st if st in EXEC_STATUSES else "unexecuted"
            b["total"] += cnt
            if st_key != "unexecuted":
                b[st_key] += cnt
    return {pid: _finalize_metrics(bucket) for pid, bucket in buckets.items()}


def list_plans(
    db: Session,
    *,
    library_id: int = 1,
    version: str = "",
    product: str = "",
    status: str = "",
    q: str = "",
) -> dict:
    query = db.query(TestPlan).filter(TestPlan.library_id == library_id)
    if version:
        query = query.filter(TestPlan.version == version)
    if product:
        query = query.filter(TestPlan.product == product)
    if status:
        query = query.filter(TestPlan.status == status)
    if q.strip():
        like = f"%{q.strip()}%"
        query = query.filter(
            (TestPlan.name.ilike(like))
            | (TestPlan.version.ilike(like))
            | (TestPlan.product.ilike(like))
            | (TestPlan.owner.ilike(like))
            | (TestPlan.customer.ilike(like))
            | (TestPlan.project.ilike(like))
            | (TestPlan.environment.ilike(like))
        )
    plans = query.order_by(TestPlan.updated_at.desc(), TestPlan.id.desc()).all()
    plan_ids = [p.id for p in plans]
    buckets = plan_case_counts(db, plan_ids)

    versions = sorted({
        v for (v,) in db.query(TestPlan.version)
        .filter(TestPlan.library_id == library_id, TestPlan.version != "")
        .distinct().all()
    }, reverse=True)
    products = sorted({
        p for (p,) in db.query(TestPlan.product)
        .filter(TestPlan.library_id == library_id, TestPlan.product != "")
        .distinct().all()
    })
    return {
        "items": [_plan_dict(p, buckets[p.id]) for p in plans],
        "total": len(plans),
        "versions": versions,
        "products": products,
        "statuses": PLAN_STATUSES,
        "exec_statuses": EXEC_STATUSES,
    }


def create_plan(
    db: Session,
    *,
    library_id: int,
    actor: str,
    name: str,
    version: str = "",
    product: str = "",
    customer: str = "",
    environment: str = "",
    project: str = "",
    owner: str = "",
    status: str = "active",
    description: str = "",
    start_date: str = "",
    end_date: str = "",
    case_ids: list[int] | None = None,
    module_id: int | None = None,
    default_assignee: str = "",
) -> dict:
    if not db.get(Library, library_id):
        raise HTTPException(404, "用例库不存在")
    if status not in PLAN_STATUSES:
        raise HTTPException(422, "不支持的计划状态")
    clean_name = (name or "").strip()
    if not clean_name:
        raise HTTPException(422, "计划名称不能为空")

    plan = TestPlan(
        library_id=library_id,
        name=clean_name[:256],
        version=(version or "").strip()[:64],
        product=(product or "").strip()[:128],
        owner=(owner or actor).strip()[:64],
        status=status,
        description=(description or "").strip(),
        start_date=(start_date or "").strip()[:16],
        end_date=(end_date or "").strip()[:16],
        created_by=actor,
    )
    _set_context(plan, customer, project, environment)
    db.add(plan)
    db.flush()

    added = inapplicable = 0
    if case_ids or module_id is not None:
        res = _bind_cases(db, plan, actor, case_ids=case_ids, module_id=module_id, assignee=default_assignee)
        added = res["added"]
        inapplicable = res["inapplicable"]

    record(db, actor, "创建测试计划", f"#{plan.id} {plan.name}", f"版本 {plan.version or '—'} · 初始用例 {added} 条")
    db.commit()
    return dict(get_plan(db, plan.id), inapplicable=inapplicable)


def update_plan(
    db: Session,
    *,
    plan_id: int,
    actor: str,
    name: str | None = None,
    version: str | None = None,
    product: str | None = None,
    customer: str | None = None,
    environment: str | None = None,
    project: str | None = None,
    owner: str | None = None,
    status: str | None = None,
    description: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict:
    plan = _load_plan(db, plan_id, lock=True)
    if status is not None:
        if status not in PLAN_STATUSES:
            raise HTTPException(422, "不支持的计划状态")
        plan.status = status
    if name is not None:
        if not name.strip():
            raise HTTPException(422, "计划名称不能为空")
        plan.name = name.strip()[:256]
    if version is not None:
        plan.version = version.strip()[:64]
    if product is not None:
        plan.product = product.strip()[:128]
    original = _context(plan)
    changes = dict(customer=customer, project=project, environment=environment)
    if any(value is not None and original[key] != value for key, value in changes.items()):
        if project and "/" in project and customer is None:
            # Changing a qualified project alone also changes the inferred customer.
            changes["customer"] = ""
        _set_context(plan, **{k: original[k] if v is None else v for k, v in changes.items()})
        if original != _context(plan):
            refs = db.query(TestPlanCase).filter(TestPlanCase.plan_id == plan.id)
            if refs.filter(TestPlanCase.exec_status != "unexecuted").first():
                raise HTTPException(409, "计划已有执行结果，请新建计划或先重置为未执行再调整客户、项目和环境")
            # A reset retains previous results in the log, never prefill a different context.
            refs.update({"actual_result": "", "bug_ids": "", "step_results": []}, synchronize_session=False)
    if owner is not None:
        plan.owner = owner.strip()[:64]
    if description is not None:
        plan.description = description.strip()
    if start_date is not None:
        plan.start_date = start_date.strip()[:16]
    if end_date is not None:
        plan.end_date = end_date.strip()[:16]
    plan.updated_at = datetime.now()
    record(db, actor, "更新测试计划", f"#{plan.id} {plan.name}", f"状态 {PLAN_STATUSES.get(plan.status, plan.status)}")
    db.commit()
    return get_plan(db, plan.id)


def delete_plan(db: Session, plan_id: int, actor: str) -> dict:
    from .delivery import Entry
    plan = _load_plan(db, plan_id, lock=True)
    # The binding is reused for retests, acceptance, sprint completion and release.
    if db.query(Entry.id).filter(
        Entry.kind == "stories",
        Entry.fields["plan_id"].as_integer() == plan.id,
        Entry.fields["status"].as_string() != "已发布",
    ).first():
        raise HTTPException(409, "仍有未发布的研发需求关联此测试计划，发布完成后才能删除")
    title = f"#{plan.id} {plan.name}"
    db.delete(plan)
    record(db, actor, "删除测试计划", title, "")
    db.commit()
    return {"ok": True}


def _bind_cases(
    db: Session,
    plan: TestPlan,
    actor: str,
    *,
    case_ids: list[int] | None = None,
    module_id: int | None = None,
    assignee: str = "",
) -> dict:
    q = db.query(TestCase).filter(
        TestCase.library_id == plan.library_id,
        TestCase.status.notin_(["deleted", "deprecated"]),
    )
    if case_ids:
        q = q.filter(TestCase.id.in_(list(dict.fromkeys(case_ids))))
    elif module_id is not None:
        q = q.filter(TestCase.module_id.in_(subtree_ids(db, module_id)))
    else:
        return {"added": 0, "skipped": 0, "inapplicable": 0}

    cases = q.order_by(TestCase.id).all()
    existing_ids = {
        cid for (cid,) in db.query(TestPlanCase.case_id).filter_by(plan_id=plan.id).all()
    }
    added = skipped = inapplicable = 0
    clean_assignee = (assignee or "").strip()[:64]
    for c in cases:
        if c.id in existing_ids:
            skipped += 1
            continue
        if not expectations.applicable(c, **_context(plan)):
            inapplicable += 1
            continue
        db.add(TestPlanCase(
            plan_id=plan.id,
            case_id=c.id,
            case_revision=c.revision,
            assignee=clean_assignee,
            exec_status="unexecuted",
            added_by=actor,
        ))
        existing_ids.add(c.id)
        added += 1
    plan.updated_at = datetime.now()
    return {"added": added, "skipped": skipped, "inapplicable": inapplicable}


def add_cases_to_plan(
    db: Session,
    *,
    plan_id: int,
    actor: str,
    case_ids: list[int] | None = None,
    module_id: int | None = None,
    assignee: str = "",
) -> dict:
    plan = _load_plan(db, plan_id, lock=True)
    if not case_ids and module_id is None:
        raise HTTPException(422, "请指定要加入计划的用例或目录")
    res = _bind_cases(db, plan, actor, case_ids=case_ids, module_id=module_id, assignee=assignee)
    record(db, actor, "测试计划添加用例", f"#{plan.id} {plan.name}", f"新增 {res['added']} 条，已存在 {res['skipped']} 条，不适用 {res['inapplicable']} 条")
    db.commit()
    return res


def remove_cases_from_plan(db: Session, *, plan_id: int, actor: str, case_ids: list[int]) -> dict:
    plan = _load_plan(db, plan_id, lock=True)
    removed = (
        db.query(TestPlanCase)
        .filter(TestPlanCase.plan_id == plan.id, TestPlanCase.case_id.in_(case_ids))
        .delete(synchronize_session=False)
    )
    plan.updated_at = datetime.now()
    record(db, actor, "测试计划移除用例", f"#{plan.id} {plan.name}", f"移除 {removed} 条")
    db.commit()
    return {"removed": removed}


def get_plan(
    db: Session,
    plan_id: int,
    *,
    exec_status: str = "",
    assignee: str = "",
    module_id: int | None = None,
    q: str = "",
    page: int = 1,
    size: int = 50,
) -> dict:
    plan = _load_plan(db, plan_id)
    paths = module_paths(db, plan.library_id)

    all_rows = (
        db.query(TestPlanCase, TestCase)
        .options(case_steps.STEP_FILES)
        .join(TestCase, TestCase.id == TestPlanCase.case_id)
        .filter(TestPlanCase.plan_id == plan.id, TestCase.status != "deleted")
        .order_by(TestPlanCase.id.asc())
        .all()
    )
    overall = _metrics_bucket()
    assignees_set = set()
    for pc, _ in all_rows:
        _add_status(overall, pc.exec_status)
        who = pc.executed_by or pc.assignee
        if who:
            assignees_set.add(who)

    sub_ids = set(subtree_ids(db, module_id)) if module_id is not None else None
    term = q.strip().casefold()
    filtered = []
    for pc, c in all_rows:
        if exec_status and pc.exec_status != exec_status:
            continue
        if assignee:
            if assignee == "__unassigned__":
                if pc.assignee or pc.executed_by:
                    continue
            elif assignee not in (pc.assignee, pc.executed_by):
                continue
        if sub_ids is not None and c.module_id not in sub_ids:
            continue
        path = paths.get(c.module_id, "")
        if term and not any(
            term in str(v).casefold()
            for v in (c.id, c.title, path, pc.assignee, pc.executed_by, pc.bug_ids, c.requirement_ids)
        ):
            continue
        filtered.append((pc, c, path))

    total_filtered = len(filtered)
    sliced = filtered[(page - 1) * size : page * size]
    last_ids = (db.query(func.max(TestExecutionLog.id)).filter(
        TestExecutionLog.plan_case_id.in_([pc.id for pc, _, _ in sliced if pc.execution_count])
    ).group_by(TestExecutionLog.plan_case_id))
    previous = dict(db.query(TestExecutionLog.plan_case_id, TestExecutionLog.expectation_snapshot)
                    .filter(TestExecutionLog.id.in_(last_ids)).all()) if sliced else {}
    items = []
    for pc, c, path in sliced:
        p0, p1, p2, p3 = split_hierarchy(path) if path else (c.product, c.module_name, c.menu_l1, c.menu_l2)
        items.append({
            "id": pc.id,
            "plan_id": plan.id,
            "case_id": c.id,
            "title": c.title,
            "priority": c.priority,
            "case_type": c.case_type,
            "version": c.version,
            "case_status": c.status,
            "module_id": c.module_id,
            "module_path": path,
            "product": p0,
            "module_name": p1,
            "menu_l1": p2,
            "menu_l2": p3,
            "precondition": c.precondition,
            "steps": _execution_steps(plan, c),
            "attachments": case_steps.step_files(c),
            "applicable": expectations.applicable(c, **_context(plan)),
            "expectation_key": _expectation_key(plan, c),
            "last_expectation": previous.get(pc.id) or None,
            "requirement_ids": c.requirement_ids,
            "case_revision": pc.case_revision,
            "latest_case_revision": c.revision,
            "has_newer_revision": c.revision > pc.case_revision,
            "assignee": pc.assignee,
            "exec_status": pc.exec_status,
            "exec_status_label": EXEC_STATUSES.get(pc.exec_status, pc.exec_status),
            "actual_result": pc.actual_result,
            "step_results": pc.step_results or [],
            "bug_ids": pc.bug_ids,
            "executed_by": pc.executed_by,
            "executed_at": pc.executed_at.isoformat() if pc.executed_at else None,
            "execution_count": pc.execution_count,
        })

    out = _plan_dict(plan, _finalize_metrics(overall))
    out.update({
        "items": [credential_guard.display(c, item, include_files=False) for (_, c, _), item in zip(sliced, items)],
        "filtered_total": total_filtered,
        "page": page,
        "size": size,
        "assignees": sorted(assignees_set),
    })
    return out


def record_execution(
    db: Session,
    *,
    plan_id: int,
    case_id: int,
    actor: str,
    exec_status: str,
    actual_result: str | None = None,
    bug_ids: str | None = None,
    step_results: list | None = None,
    expectation_key: str | None = None,
    assignee: str | None = None,
) -> dict:
    if exec_status not in EXEC_STATUSES:
        raise HTTPException(422, "不支持的执行结果状态")
    plan = _load_plan(db, plan_id, lock=True)
    pc = db.query(TestPlanCase).filter_by(plan_id=plan.id, case_id=case_id).first()
    if not pc:
        raise HTTPException(404, "该用例不在当前测试计划中")
    case = db.get(TestCase, case_id)
    if not case or case.status == "deleted":
        raise HTTPException(404, "用例不存在")
    snapshot = _snapshot(plan, case, expectation_key) if exec_status != "unexecuted" else None
    now = datetime.now()
    pc.exec_status = exec_status
    if actual_result is not None:
        pc.actual_result = actual_result.strip()
    if bug_ids is not None:
        pc.bug_ids = bug_ids.strip()[:256]
    if step_results is not None:
        pc.step_results = step_results
    elif pc.case_revision != case.revision:
        pc.step_results = []
    if assignee is not None:
        pc.assignee = assignee.strip()[:64]
    pc.case_revision = case.revision

    if exec_status == "unexecuted":
        pc.executed_by = ""
        pc.executed_at = None
    else:
        pc.executed_by = actor
        pc.executed_at = now
        pc.execution_count = (pc.execution_count or 0) + 1
        db.add(TestExecutionLog(
            plan_id=plan.id,
            plan_case_id=pc.id,
            **_execution_source(plan, case),
            case_id=case_id,
            case_revision=pc.case_revision,
            expectation_snapshot=snapshot,
            exec_status=exec_status,
            actual_result=pc.actual_result,
            bug_ids=pc.bug_ids,
            executed_by=actor,
            executed_at=now,
        ))
    plan.updated_at = now
    record(
        db,
        actor,
        "记录测试执行结果",
        f"计划 #{plan.id} · 用例 #{case_id}",
        f"{EXEC_STATUSES[exec_status]}" + (f" · 缺陷 {pc.bug_ids}" if pc.bug_ids else ""),
    )
    db.commit()
    return {
        "plan_id": plan.id,
        "case_id": case_id,
        "exec_status": pc.exec_status,
        "exec_status_label": EXEC_STATUSES[pc.exec_status],
        "actual_result": pc.actual_result,
        "bug_ids": pc.bug_ids,
        "assignee": pc.assignee,
        "executed_by": pc.executed_by,
        "executed_at": pc.executed_at.isoformat() if pc.executed_at else None,
        "execution_count": pc.execution_count,
    }


def batch_execute_or_assign(
    db: Session,
    *,
    plan_id: int,
    actor: str,
    case_ids: list[int],
    exec_status: str | None = None,
    expectation_keys: dict[int, str] | None = None,
    assignee: str | None = None,
    actual_result: str = "",
    bug_ids: str = "",
) -> dict:
    if exec_status is not None and exec_status not in EXEC_STATUSES:
        raise HTTPException(422, "不支持的执行结果状态")
    if exec_status is None and assignee is None:
        raise HTTPException(422, "请指定要批量更新的执行结果或执行人")
    plan = _load_plan(db, plan_id, lock=True)
    rows = (
        db.query(TestPlanCase, TestCase)
        .join(TestCase, TestCase.id == TestPlanCase.case_id)
        .filter(TestPlanCase.plan_id == plan.id, TestPlanCase.case_id.in_(case_ids), TestCase.status != "deleted")
        .all()
    )
    now = datetime.now()
    updated = 0
    for pc, c in rows:
        if assignee is not None:
            pc.assignee = assignee.strip()[:64]
        if exec_status is not None:
            pc.exec_status = exec_status
            if pc.case_revision != c.revision:
                pc.step_results = []
            pc.case_revision = c.revision
            if actual_result:
                pc.actual_result = actual_result.strip()
            if bug_ids:
                pc.bug_ids = bug_ids.strip()[:256]
            if exec_status == "unexecuted":
                pc.executed_by = ""
                pc.executed_at = None
            else:
                pc.executed_by = actor
                pc.executed_at = now
                pc.execution_count = (pc.execution_count or 0) + 1
                db.add(TestExecutionLog(
                    plan_id=plan.id,
                    plan_case_id=pc.id,
                    **_execution_source(plan, c),
                    case_id=c.id,
                    case_revision=c.revision,
                    expectation_snapshot=_snapshot(plan, c, None if expectation_keys is None else expectation_keys.get(c.id, "")),
                    exec_status=exec_status,
                    actual_result=pc.actual_result,
                    bug_ids=pc.bug_ids,
                    executed_by=actor,
                    executed_at=now,
                ))
        updated += 1
    plan.updated_at = now
    detail_parts = []
    if assignee is not None:
        detail_parts.append(f"指派 {assignee or '未指派'}")
    if exec_status is not None:
        detail_parts.append(f"结果 {EXEC_STATUSES[exec_status]}")
    record(db, actor, "批量更新计划执行", f"#{plan.id} {plan.name}", f"{updated} 条 · " + " / ".join(detail_parts))
    db.commit()
    return {"updated": updated}


def execution_statistics(
    db: Session,
    *,
    library_id: int = 1,
    plan_id: int | None = None,
    version: str = "",
    product: str = "",
) -> dict:
    """按版本、模块、执行人多维统计用例总数、已执行数、未执行数、通过率、失败率及阻塞情况。"""
    paths = module_paths(db, library_id)
    # A plan with no target version can contain several different case versions.
    # Use exactly the same expression in the selector, filters and breakdown.
    effective_version = func.coalesce(
        func.nullif(func.trim(TestPlan.version), ""),
        func.nullif(func.trim(TestCase.version), ""),
        "未指定版本",
    )
    rows = (
        db.query(
            TestPlanCase.exec_status, TestPlanCase.executed_by, TestPlanCase.assignee,
            TestCase.module_id, TestCase.product, TestCase.module_name,
            effective_version.label("effective_version"),
        )
        .select_from(TestPlanCase)
        .join(TestPlan, TestPlan.id == TestPlanCase.plan_id)
        .join(TestCase, TestCase.id == TestPlanCase.case_id)
        .filter(TestPlan.library_id == library_id, TestCase.status != "deleted")
    )
    all_versions = sorted((v for v, in rows.with_entities(effective_version).distinct()), reverse=True)
    if plan_id is not None:
        rows = rows.filter(TestPlan.id == plan_id)
    if version:
        rows = rows.filter(effective_version == version)
    if product:
        rows = rows.filter(TestPlan.product == product)

    summary = _metrics_bucket()
    by_version_map: dict[str, dict] = defaultdict(_metrics_bucket)
    by_module_map: dict[str, dict] = defaultdict(_metrics_bucket)
    by_executor_map: dict[str, dict] = defaultdict(_metrics_bucket)

    for row in rows:
        path = paths.get(row.module_id, "")
        p0, p1, _, _ = split_hierarchy(path) if path else (row.product, row.module_name, "", "")
        mod_key = " / ".join(x for x in (p0, p1) if x) or "未归类模块"
        exec_key = row.executed_by or row.assignee or "未指派"

        _add_status(summary, row.exec_status)
        _add_status(by_version_map[row.effective_version], row.exec_status)
        _add_status(by_module_map[mod_key], row.exec_status)
        _add_status(by_executor_map[exec_key], row.exec_status)

    def format_group(mapping: dict[str, dict], key_name: str) -> list[dict]:
        items = [{key_name: k, "label": k, **_finalize_metrics(v)} for k, v in mapping.items()]
        items.sort(key=lambda r: (-r["total"], r["label"]))
        return items

    all_plans = (
        db.query(TestPlan.id, TestPlan.name, TestPlan.version, TestPlan.status)
        .filter(TestPlan.library_id == library_id)
        .order_by(TestPlan.id.desc())
        .all()
    )

    return {
        "summary": _finalize_metrics(summary),
        "by_version": format_group(by_version_map, "version"),
        "by_module": format_group(by_module_map, "module"),
        "by_executor": format_group(by_executor_map, "executor"),
        "plans": [{"id": p.id, "name": p.name, "version": p.version, "status": p.status} for p in all_plans],
        "versions": all_versions,
    }


def case_execution_history(db: Session, case_id: int) -> dict:
    """查看单条用例在各测试计划中的独立执行结果及历史记录。"""
    plan_rows = (
        db.query(TestPlanCase, TestPlan)
        .join(TestPlan, TestPlan.id == TestPlanCase.plan_id)
        .filter(TestPlanCase.case_id == case_id)
        .order_by(TestPlan.id.desc())
        .all()
    )
    logs = (
        db.query(TestExecutionLog)
        .filter(TestExecutionLog.case_id == case_id)
        .order_by(TestExecutionLog.executed_at.desc(), TestExecutionLog.id.desc())
        .limit(50)
        .all()
    )
    return {
        "plans": [
            {
                "plan_id": p.id,
                "plan_name": p.name,
                "version": p.version,
                "plan_status": p.status,
                "exec_status": pc.exec_status,
                "exec_status_label": EXEC_STATUSES.get(pc.exec_status, pc.exec_status),
                "assignee": pc.assignee,
                "executed_by": pc.executed_by,
                "executed_at": pc.executed_at.isoformat() if pc.executed_at else None,
                "actual_result": pc.actual_result,
                "bug_ids": pc.bug_ids,
                "execution_count": pc.execution_count,
                "case_revision": pc.case_revision,
            }
            for pc, p in plan_rows
        ],
        "logs": [
            {
                "id": lg.id,
                "plan_id": lg.source_plan_id or lg.plan_id,
                "plan_name": lg.plan_name,
                "version": lg.version,
                "plan_removed": lg.plan_id is None,
                "reference_removed": lg.plan_case_id is None,
                "case_revision": lg.case_revision,
                "expectation_snapshot": credential_guard.redact_credentials(lg.expectation_snapshot) or None,
                "exec_status": lg.exec_status,
                "exec_status_label": EXEC_STATUSES.get(lg.exec_status, lg.exec_status),
                "actual_result": lg.actual_result,
                "bug_ids": lg.bug_ids,
                "executed_by": lg.executed_by,
                "executed_at": lg.executed_at.isoformat() if lg.executed_at else None,
            }
            for lg in logs
        ],
    }


def batch_case_exec_summaries(db: Session, case_ids: list[int]) -> dict[int, dict]:
    if not case_ids:
        return {}
    rows = (
        db.query(
            TestPlanCase.case_id,
            func.count(TestPlanCase.id),
            func.coalesce(func.sum(TestPlanCase.execution_count), 0),
            func.max(TestPlanCase.executed_at),
        )
        .filter(TestPlanCase.case_id.in_(case_ids))
        .group_by(TestPlanCase.case_id)
        .all()
    )
    out = {}
    for cid, plan_cnt, exec_cnt, last_at in rows:
        out[cid] = {
            "plan_count": int(plan_cnt or 0),
            "execution_count": int(exec_cnt or 0),
            "last_executed_at": last_at.isoformat() if last_at else None,
        }
    # The active membership count can drop to zero. Historical executions
    # still count, including those before a reset or a later re-addition.
    logs = (
        db.query(TestExecutionLog.case_id, func.count(TestExecutionLog.id), func.max(TestExecutionLog.executed_at))
        .filter(TestExecutionLog.case_id.in_(case_ids))
        .group_by(TestExecutionLog.case_id)
    )
    for cid, count, last_at in logs:
        item = out.setdefault(cid, {"plan_count": 0, "execution_count": 0, "last_executed_at": None})
        item["execution_count"] = max(item["execution_count"], count)
        if last_at:
            item["last_executed_at"] = max(item["last_executed_at"] or "", last_at.isoformat())
    return out
