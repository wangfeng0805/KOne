"""Case applicability. A shared case is one record. Empty projects are unclassified."""

import re

from sqlalchemy import cast, func, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Query

from ..models import TestCase

STANDARD = "*"
UNCLASSIFIED = "?"
SEPARATOR = r"[,，;；、\n]"


def normalize(values: list[str], *, projects: bool = False) -> list[str]:
    """Use exact, case-sensitive project keys. Optional customer prefix: 客户/项目."""
    if not isinstance(values, list) or any(not isinstance(v, str) for v in values):
        raise ValueError("项目和标签需要使用文本列表")
    result = []
    for raw in values:
        name = raw.strip()
        if not name:
            continue
        if len(name) > 96 or re.search(SEPARATOR + r"|[\x00-\x1f]", name) or name.startswith("="):
            raise ValueError("项目或标签最长 96 字，不能包含分隔符、控制字符或以等号开头")
        if projects:
            if name == "标准通用":
                name = STANDARD
            if name in {UNCLASSIFIED, "待归类"} or any(not p.strip() for p in name.split("/")):
                raise ValueError("请填写有效项目，待归类请留空")
            name = "/".join(p.strip() for p in name.split("/"))
        if name not in result:
            result.append(name)
    if projects and STANDARD in result and len(result) > 1:
        raise ValueError("标准通用与指定项目不能同时选择")
    if len(result) > 64:
        raise ValueError("每条用例最多可设置 64 个项目和 64 个标签")
    return result


def customers(projects: list[str]) -> list[str]:
    return sorted({p.split("/", 1)[0] for p in projects if "/" in p})


def matches(projects: list[str], project: str) -> bool:
    if not project:
        return True
    if project == UNCLASSIFIED:
        return not projects
    return bool(projects and (STANDARD in projects or project in projects))


def allowed(projects: list[str], tags: list[str], filters: dict) -> bool:
    project = filters.get("project")
    customer = filters.get("customer")
    if customer and project and project != STANDARD and not project.startswith(customer + "/"):
        return False
    if customer and STANDARD not in projects and customer not in customers(projects):
        return False
    return matches(projects, project) and all(tag in tags for tag in filters.get("tags") or ())


def environment_condition(db, name):
    col = TestCase.environments
    if db.get_bind().dialect.name == "postgresql":
        match = cast(col, JSONB).contains([name])
    else:
        entries = func.json_each(col).table_valued("value")
        match = select(1).select_from(entries).where(entries.c.value == name).exists()
    return or_(func.json_array_length(col) == 0, match)


def apply_filters(
    query: Query, project: str = "", customer: str = "", tags: list[str] | None = None
) -> Query:
    """Scope the database query before counts, pagination, export and candidate hydration."""
    if not (project or customer or tags):
        return query
    postgres = query.session.get_bind().dialect.name == "postgresql"

    def contains(column, name):
        if postgres:
            return cast(column, JSONB).contains([name])
        entries = func.json_each(column).table_valued("value")
        return select(1).select_from(entries).where(entries.c.value == name).exists()

    col = TestCase.projects
    if customer and project and project != STANDARD and not project.startswith(customer + "/"):
        return query.filter(False)
    if project == UNCLASSIFIED:
        query = query.filter(func.json_array_length(col) == 0)
    elif project:
        query = query.filter(or_(contains(col, STANDARD), contains(col, project)))
    elif customer:
        source = func.json_array_elements_text(col) if postgres else func.json_each(col)
        entries = source.table_valued("value")
        is_customer = (
            select(1)
            .select_from(entries)
            .where(entries.c.value.startswith(customer + "/", autoescape=True))
            .exists()
        )
        query = query.filter(or_(contains(col, STANDARD), is_customer))
    for tag in tags or ():
        query = query.filter(contains(TestCase.tags, tag))
    return query
