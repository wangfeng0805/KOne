"""Literal search. Each step, expectation and requirement ID has its own searchable value."""
import re

from sqlalchemy import Column, ForeignKey, Integer, Table, Text, and_, case, delete, func, or_, select, text

from ..db import Base
from ..models import TestCase as C
from .modules import split_hierarchy
from .scope import apply_filters

values = Table("case_search_values", Base.metadata,
               Column("case_id", ForeignKey("test_cases.id", ondelete="CASCADE"), primary_key=True),
               Column("field", Text, primary_key=True),
               Column("position", Integer, primary_key=True),
               Column("value", Text, nullable=False))
v = values.c


def install(engine):
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        conn.execute(text("""CREATE INDEX IF NOT EXISTS ix_case_value_trgm
            ON case_search_values USING gin (value gin_trgm_ops)"""))
        # A two-character substring has no interior trigram. Index adjacent pairs separately.
        conn.execute(text("""CREATE OR REPLACE FUNCTION kasi_search_pairs(s text) RETURNS text[]
            LANGUAGE SQL IMMUTABLE STRICT PARALLEL SAFE AS $$
            SELECT ARRAY(SELECT DISTINCT substr(s,i,2) FROM generate_series(1,length(s)-1) AS i)
            $$"""))
        conn.execute(text("""CREATE INDEX IF NOT EXISTS ix_case_value_pairs
            ON case_search_values USING gin (kasi_search_pairs(value))"""))


def step_gaps(steps):
    """Index missing text only. Whether a step needs a separate assertion is a human decision."""
    if not steps:
        yield "no_steps"
        return
    if any(not (s.get("step") or "").strip() for s in steps):
        yield "no_action"
    missing = sum(not (s.get("expected") or "").strip() for s in steps)
    if missing:
        yield "no_expected" if missing == len(steps) else "some_expected"


def gap_condition(gap):
    cases = select(v.case_id).where(v.field == "step_gap")
    if gap != "incomplete":
        cases = cases.where(v.value == gap)
    return C.id.in_(cases)


def fields(c, path):
    for key in ('title','keywords','precondition','version','case_type','zentao_id',
                'bug_ids','prd_doc','design_doc','priority','id'):
        yield key, str(getattr(c, key) or '')
    yield 'path', path
    for key in ('tags', 'projects'):
        for value in getattr(c, key, []) or []:
            yield key, '标准通用' if key == 'projects' and value == '*' else value
    yield from zip(('product','module_name','menu_l1','menu_l2'), split_hierarchy(path))
    for req in re.split(r'[,，;；\s]+', c.requirement_ids or ''):
        yield 'requirement_ids', req
    for step in c.steps or []:
        yield 'step', step.get('step')
        yield 'expected', step.get('expected')
    for a in c.attachments:
        yield 'caption', a.caption
    for gap in step_gaps(c.steps):
        yield 'step_gap', gap


def refresh(db, rows):
    """Replace changed documents only, including during startup backfill."""
    if not rows:
        return
    current = {}
    for cid, key, pos, val in db.execute(select(values).where(v.case_id.in_(rows.keys()))):
        current.setdefault(cid, {})[key, pos] = val
    changed = {cid: fields for cid, fields in rows.items() if current.get(cid) != fields}
    if changed:
        db.execute(delete(values).where(v.case_id.in_(changed.keys())))
        records = [dict(case_id=cid, field=k, position=i, value=value)
                   for cid, fields in changed.items() for (k,i),value in fields.items()]
        db.execute(values.insert(), records)


def document(c, path):
    return {(k,i): val.strip().lower() for i,(k,val) in enumerate(fields(c,path)) if val and val.strip()}


def matching(db, term, field=None, equal=False):
    term = term.lower()
    clause = v.value == term if equal else v.value.contains(term, autoescape=True)
    if len(term) == 2 and db.get_bind().dialect.name == 'postgresql':
        from sqlalchemy.dialects.postgresql import ARRAY, array
        clause = and_(func.kasi_search_pairs(v.value).op('@>')(array([term]).cast(ARRAY(Text))), clause)
    if field:
        clause = and_(v.field == field, clause)
    else:
        clause = and_(v.field.notin_(['priority','version','case_type','step_gap']), clause)
    return select(v.case_id).where(clause)


def requirement_filter(db, value):
    term = value.strip().lower()
    bare = term.removeprefix("#")
    if bare and re.fullmatch(r"[a-z0-9][a-z0-9_-]*", bare):
        clause = and_(v.field == "requirement_ids", v.value.in_((bare, "#" + bare)))
        if len(bare) == 2 and db.get_bind().dialect.name == "postgresql":
            from sqlalchemy.dialects.postgresql import ARRAY, array
            clause = and_(func.kasi_search_pairs(v.value).op("@>")(array([bare]).cast(ARRAY(Text))), clause)
        return C.id.in_(select(v.case_id).where(clause))
    return C.id.in_(matching(db, term, "requirement_ids", equal=True))


def query_cases(db, filters, query, rules):
    q = apply_filters(db.query(C).filter(C.status != "deleted"), filters.get("project"), filters.get("customer"), filters.get("tags"))
    for key in ('library_id','source','version','case_type'):
        if filters.get(key):
            q = q.filter(getattr(C,key) == filters[key])
    for key, col in [('module_ids',C.module_id),('priority',C.priority),('status',C.status)]:
        if filters.get(key) is not None and (filters[key] or key == 'module_ids'):
            q = q.filter(col.in_(filters[key]))
    if filters.get('stage'):
        q = q.filter((',' + C.stage + ',').contains(',' + filters['stage'] + ',', autoescape=True))
    if filters.get('requirement_ids'):
        q = q.filter(requirement_filter(db, filters['requirement_ids']))
    if filters.get('exclude_id'):
        q = q.filter(C.id != filters['exclude_id'])
    if rules:
        for r in rules:
            hit = C.id.in_(matching(db, r.value, r.field, r.op in ('eq','ne')))
            q = q.filter(~hit if r.op in ('ne','not_contains') else hit)
    elif m := re.fullmatch(r'#(\d{1,9})', query.strip()):
        q = q.filter(or_(C.id == int(m[1]), C.zentao_id == str(int(m[1]))))
    else:
        terms = list(dict.fromkeys(query.lower().split()))
        if not terms:
            return q.filter(False)
        for t in terms:
            q = q.filter(C.id.in_(matching(db,t)))
        titles = [func.lower(C.title).contains(t, autoescape=True) for t in terms]
        q = q.order_by(case((and_(*titles),1),else_=0).desc(),
                       sum(case((hit,1),else_=0) for hit in titles).desc())
    return q.order_by(C.id.desc())
