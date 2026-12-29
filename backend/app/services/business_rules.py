"""Resolution shared by the knowledge center, product Q&A PRD preflight and delegated QA."""
from collections import defaultdict

from fastapi import HTTPException
from sqlalchemy import and_

from ..domain.product_catalog import canonical_product
from ..models.business_rules import BusinessRule as Rule, RuleVersion
from .search_index import tokenize

DIMENSIONS = ("module", "version", "environment")


def overlaps(a, b):
    """A project wins over standard. Inside a project reject incomparable scopes."""
    if a.project != b.project:
        return False
    if any(getattr(a, k) and getattr(b, k) and getattr(a, k) != getattr(b, k) for k in DIMENSIONS):
        return False
    left = {k for k in DIMENSIONS if getattr(a, k)}
    right = {k for k in DIMENSIONS if getattr(b, k)}
    return not (left < right or right < left)


def check_conflicts(db, row):
    family = db.query(Rule).filter_by(library_id=row.library_id, product=row.product, code=row.code)
    for candidate in family.filter(Rule.id != row.id, Rule.approved.is_not(None)).all():
        if overlaps(row, candidate):
            raise HTTPException(409, f"与 #{candidate.id} 的适用范围交叉冲突，请统一范围或先停用旧规则")


def current(db, library_id, stage):
    head = getattr(Rule, stage)
    return db.query(Rule, RuleVersion).join(RuleVersion, and_(
        RuleVersion.rule_id == Rule.id, RuleVersion.number == head
    )).filter(Rule.library_id == library_id, RuleVersion.retired_at.is_(None))


def options(db, library_id, labels):
    """Only expose filter labels of product-authorized, deployed versions."""
    visible = current(db, library_id, "deployed").filter(RuleVersion.allow_ai.is_(True),
                                                        RuleVersion.allow_product.is_(True))
    for row in visible.with_entities(Rule.product, Rule.project, Rule.module, Rule.version, Rule.environment).distinct():
        for key, value in row._mapping.items():
            if value:
                labels[key].add(value)
        labels["knowledge_type"].add("已上线规则")


def resolve(db, library_id, *, product, module="", project="", version="", environment="",
            stage="deployed", audience="product"):
    if not library_id or not product:
        return []
    matching = current(db, library_id, stage).filter(
        Rule.product == canonical_product(product), Rule.project.in_(["", project]),
        Rule.module.in_(["", module]), Rule.version.in_(["", version]),
        Rule.environment.in_(["", environment]))
    by_code = defaultdict(list)
    for rule, revision in matching.populate_existing():
        rank = (bool(rule.project), sum(bool(getattr(rule, k)) for k in DIMENSIONS))
        by_code[rule.code].append((rank, rule, revision))
    results = []
    for rows in by_code.values():
        rows.sort(key=lambda item: item[0], reverse=True)
        rank, rule, revision = rows[0]
        # Resolve precedence *before* grants and keyword ranking. An inaccessible
        # override must not silently return an inapplicable general rule.
        if len(rows) > 1 and rows[1][0] == rank:
            continue
        if audience != "human" and (not revision.allow_ai or (audience == "product" and not revision.allow_product)):
            continue
        results.append((rule, revision))
    return results


def citation(r, v, stage):
    state = "已登记上线" if stage == "deployed" else "已批准设计"
    return dict(id=f"br:{r.id}:{v.number}", title=f"{state} · {v.title}",
                product=r.product, module=r.module, project=r.project, version=r.version,
                environment=r.environment, location=f"{state} · {r.code} · R{v.number} · {v.source}",
                text=v.content, revision=v.number)


def ranked(rows, query, stage, limit):
    if not rows:
        return []
    terms = {k for k in tokenize(query) if len(k) >= 2}
    hits = []
    for r, v in rows:
        score = (5 * int(r.code.lower() in query.lower()) + 3 * int(v.title in query)
                 + 2 * len(terms.intersection(tokenize(v.title))) + len(terms.intersection(tokenize(v.content))))
        if score:
            hits.append((score, citation(r, v, stage)))
    hits.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
    return [hit for _, hit in hits[:limit]]


def evidence(db, library_id, query, *, stage="deployed", audience="product", limit=4, **scope):
    rows = resolve(db, library_id, stage=stage, audience=audience, **scope)
    return ranked(rows, query, stage, limit)
