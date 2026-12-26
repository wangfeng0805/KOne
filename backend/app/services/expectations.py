"""Resolve per-step rules without mutating the shared case or its revision."""
from fastapi import HTTPException

from . import scope


def normalize_environments(values: list[str]) -> list[str]:
    try:
        names = scope.normalize(values)
    except ValueError as exc:
        raise ValueError("适用环境最多 64 项，每项不超过 96 字，不能含分隔符、控制字符或以等号开头") from exc
    if any(v in {"*", "?", "不限环境"} for v in names):
        raise ValueError("适用于所有环境时请留空")
    return names


def context(customer="", project="", environment=""):
    """Canonical scope. A qualified project carries its own customer."""
    customer, project, environment = (v.strip() for v in (customer, project, environment))
    if "/" in project:
        owner, _, suffix = project.partition("/")
        if customer and customer != owner.strip():
            raise ValueError("客户与项目所属客户不一致")
        customer = owner.strip()
        project = customer + "/" + suffix.strip()
    elif customer and project and project not in ("*", "?"):
        project = customer + "/" + project
    return customer, project, environment


def normalize_rule(customer, project, environment):
    if customer and ("/" in customer or customer in ("*", "?")):
        raise ValueError("客户请填单个客户名称")
    if customer:
        scope.normalize([customer])
    if project:
        project = scope.normalize([project], projects=True)[0]
        if project == scope.STANDARD:
            raise ValueError("不限项目时请留空")
    if environment:
        normalize_environments([environment])
    if not (customer or project or environment):
        raise ValueError("定制预期至少指定客户、项目或环境之一")
    key = context(customer, project, environment)
    if len(key[1]) > 96:
        raise ValueError("客户和项目组合后最多 96 字")
    return key


def _in_scope(projects, environments, customer, project, environment):
    if environment and environments and environment not in environments:
        return False
    if not projects or scope.STANDARD in projects:
        return True
    if project:
        return project in projects
    return not customer or customer in scope.customers(projects)


def applicable(case, *, customer="", project="", environment=""):
    return _in_scope(case.projects, case.environments, *context(customer, project, environment))


def validate_case(projects, environments, steps):
    for index, step in enumerate(steps, 1):
        rules = step.get("expected_overrides") or []
        if not rules:
            continue
        if not (step.get("step") or "").strip() or not (step.get("expected") or "").strip():
            raise HTTPException(422, f"第 {index} 步配置定制预期前请填写操作及标准预期")
        seen = set()
        for rule in rules:
            key = context(rule.get("customer", ""), rule.get("project", ""), rule.get("environment", ""))
            if key in seen:
                raise HTTPException(422, f"第 {index} 步的定制预期适用条件重复")
            if not _in_scope(projects, environments, *key):
                raise HTTPException(422, f"第 {index} 步的定制预期超出用例的适用项目或环境")
            seen.add(key)


def resolve_steps(steps, *, customer="", project="", environment=""):
    target = context(customer, project, environment)
    result = []
    for step in steps:
        best = None
        priority = (False, False, False)
        for rule in step.get("expected_overrides") or []:
            keys = context(rule.get("customer", ""), rule.get("project", ""), rule.get("environment", ""))
            if any(key and key != value for key, value in zip(keys, target)):
                continue
            rank = (bool(keys[1]), bool(keys[0]), bool(keys[2]))
            if rank > priority:
                best, priority = rule, rank
        standard = step.get("expected", "")
        row = {k: v for k, v in step.items() if k != "expected_overrides"}
        result.append(dict(row, standard_expected=standard, matched_override=best,
                           expected=best["expected"] if best else standard))
    return result
