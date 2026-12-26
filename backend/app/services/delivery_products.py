"""Product development and customer delivery use independent, revisioned workspaces."""
from datetime import date, datetime, timezone, timedelta

from fastapi import HTTPException

from ..domain.product_catalog import OFFICIAL_PRODUCT_MODULES, canonical_product
from ..models import FeatureSpec, Library, Module
from . import delivery as rd
from .audit import record

PRODUCT_TITLE = '日常研发'
OPEN_PROJECT_STATES = ('未开始', '进行中', '已挂起')
DELIVERY_FIELDS = {'customer': 120, 'scope': 4000, 'milestones': 2000, 'uat': 2000}


def _libraries(db):
    return db.query(Library).order_by((Library.name == '测试组标准产品测试用例库').desc(), Library.sort, Library.id)


def _roots(db, library_id, product):
    roots = (db.query(Module.id, Module.name).filter_by(library_id=library_id, parent_id=None)
             .order_by(Module.sort, Module.id))
    return [mid for mid, name in roots if canonical_product(name) == product]


def case_module(db, workspace, fallback_library_id=0):
    """Look up the current root, never reuse stale IDs after a catalog edit."""
    lid = workspace.get('library_id') or fallback_library_id
    if not lid:
        library = _libraries(db).first()
        if not library:
            return 0
        lid = library.id
    ids = _roots(db, lid, workspace['product'])
    return ids[0] if ids else 0


def _catalog(c, library, product, known):
    """Resolve the shared directory without materializing a document or test case."""
    ids = _roots(c.db, library.id, product)
    modules = list(OFFICIAL_PRODUCT_MODULES.get(product, ()))
    if ids:
        children = (c.db.query(Module.name).filter(Module.parent_id.in_(ids))
                    .order_by(Module.sort, Module.id))
        modules.extend(name for name, in children)
    specs = (c.db.query(FeatureSpec.product, FeatureSpec.module_name)
             .filter_by(library_id=library.id).distinct().order_by(FeatureSpec.product, FeatureSpec.module_name))
    matches = [module for name, module in specs if canonical_product(name) == product]
    modules.extend(matches)
    if not ids:
        # Existing official names can have a slash (e.g. API for website / mini app).
        # Do not create an ambiguous module path in that case.
        if any(ch in product for ch in '/>＞'):
            rd.check(known, '新产品名称不能包含目录分隔符 / 或 >')
        else:
            c.db.add(Module(library_id=library.id, name=product))
            record(c.db, c.user.username, '创建目录', product, '研发管理新建产品')
    groups = dict.fromkeys(m.strip() for m in modules if m and 0 < len(m.strip()) <= 80 and '\x00' not in m)
    return list(groups)[:200] or ['通用']


def create_product(c):
    rd.require_access(c.admin)
    raw = c.text('product', limit=100)
    product = canonical_product(raw)
    rd.check(product and product.isprintable() and len(product) <= 100, '请填写有效的产品名称')
    libraries = _libraries(c.db)
    if 'library_id' in c.b:
        libraries = libraries.filter_by(id=c.num('library_id'))
    # Coordinate with catalog edits. A NULL parent defeats SQL unique constraints on roots.
    library = libraries.with_for_update().first()
    rd.check(library, '请选择有效的用例库')
    names = {name for group in rd.product_groups(c.db, c.user).values() for name in group}
    if c.op == 'product_version_create' or ('from_catalog' in c.b and c.flag('from_catalog')):
        rd.check(raw in names, '产品目录已变更，请刷新后重新选择已有产品')
    if product not in names:
        product = next((n for n in sorted(names) if n.casefold() == product.casefold()), product)
    if c.b.get('from_catalog') is False and product in names:
        raise HTTPException(409, '产品目录中已有同名产品，请选择已有产品')
    if c.db.query(rd.Project.id).filter_by(product=product, title=PRODUCT_TITLE).first():
        raise HTTPException(409, '该产品已启用，请返回我的产品进入现有工作区')
    pm, lead = c.num('pm'), c.num('lead')
    lane = c.text('pair_lane', required=False, limit=10)
    roles = {str(c.uid): ['项目管理员']}
    if lane:
        rd.check(lane in rd.DEV, '请选择开发岗位')
        rd.check(pm != lead, '两人协作需要选择不同的产品负责人和研发负责人')
        roles.setdefault(str(pm), []).extend(['产品', '测试', '发版'])
        roles.setdefault(str(lead), []).extend(['研发负责人', lane])
    else:
        roles[str(c.uid)].append('发版')
        roles.setdefault(str(pm), []).append('产品')
        roles.setdefault(str(lead), []).append('研发负责人')
    # The legacy first-version command starts with the single generic module.
    modules = ['通用'] if c.op == 'product_version_create' else _catalog(c, library, product, product in names)
    settings = dict(op='product_create', product=product, title=PRODUCT_TITLE, pm=pm, lead=lead,
                    release=pm if lane else c.uid, roles=roles, modules=modules, library_id=library.id,
                    qa_map=dict.fromkeys(modules, pm) if lane else {})
    workspace = rd.configure(rd.Context(c.db, c.user, settings), None)
    c.db.flush()
    return workspace


def workspace_settings(c, product, title):
    """Only product_create can establish a daily workspace. Never trust client kind or scope."""
    kind = c.p.get('kind', 'product' if c.op == 'product_create' else 'delivery')
    rd.check(c.b.get('kind', kind) == kind, '不能变更工作区类型')
    if kind == 'product':
        rd.check(title == PRODUCT_TITLE and product == c.p.get('product', product), '请保留原产品和工作区名称')
        rd.check(c.b.get('products', [product]) == [product], '产品研发只能维护当前产品')
        library_id = c.p.get('library_id', 0) if c.p else c.num('library_id')
        return dict(kind=kind, products=[product], library_id=library_id)

    rd.check(title != PRODUCT_TITLE, '「日常研发」为产品工作区保留名称，请填写交付项目名称')
    previous = c.p.get('products', [])
    # Older clients only send the main product. Preserve their existing links.
    linked = c.b.get('products', previous[1:])
    rd.check(isinstance(linked, list) and len(linked) <= 200 and all(
        isinstance(n, str) and 0 < len(n) <= 100 and n.strip() == n and '\x00' not in n for n in linked),
        '请选择有效的关联产品')
    products = list(dict.fromkeys([product, *linked]))
    rd.check(len(products) <= 200, '每个交付项目最多关联 200 个产品')
    # Existing links can be retained if a library was subsequently restricted or renamed.
    additions = set(products) - set(previous)
    if product != c.p.get('product'):
        additions.add(product)
    if additions:
        names = {name for group in rd.product_groups(c.db, c.user).values() for name in group}
        rd.check(additions <= names, '请从现有产品目录中选择所属及关联产品，目录有变动时请刷新后重试')
    fields = {k: c.text(k, False, limit) if k in c.b else c.p.get(k, '') for k, limit in DELIVERY_FIELDS.items()}
    # Tracking is maintained separately from iteration/release state. Unknown legacy
    # projects stay unknown until a manager chooses a status, even on unrelated edits.
    if 'project_status' in c.b or 'project_status' in c.p or not c.p:
        status = c.b.get('project_status', c.p.get('project_status', '未开始'))
        rd.check(status in (*OPEN_PROJECT_STATES, '已关闭'), '请选择有效的项目状态')
        fields['project_status'] = status
    for key in ('plan_start', 'plan_end'):
        fields[key] = c.p.get(key, '')
        if key in c.b:
            fields[key] = '' if c.b[key] == '' else c.date(key)
    rd.check(not fields['plan_start'] or not fields['plan_end'] or fields['plan_start'] <= fields['plan_end'],
             '计划结束日期不能早于计划开始日期')
    return dict(kind=kind, products=products, **fields)


def portfolio(db, projects, user):
    """Summarize visible workspaces in one query. Linked products do not share records or access."""
    rows = {}
    today = datetime.now(timezone(timedelta(hours=8))).date()
    for p in projects:
        roles = p['roles'].get(str(user.id), [])
        manage = user.role == 'admin' or '项目管理员' in roles
        version = user.role == 'admin' or '产品' in roles
        stats = dict(current_version='', planned_version='', planned_date='', planned=0, iteration='',
                     iteration_end='', active_iterations=[], planned_versions=[], pending=0, testing=0,
                     bugs=0, members=len(p['roles']))
        rows[p['id']] = dict(id=p['id'], product=p['product'], title=p['title'], revision=p['revision'],
                             kind=p['kind'], products=p['products'], customer=p.get('customer', ''), stats=stats,
                             can_version=version, can_iteration=version or '研发负责人' in roles, can_manage=manage)
        if p['kind'] == 'delivery':
            status, end = p.get('project_status', ''), p.get('plan_end', '')
            overdue = (today - date.fromisoformat(end)).days if end and status in OPEN_PROJECT_STATES else 0
            rows[p['id']].update(project_status=status, plan_start=p.get('plan_start', ''), plan_end=end,
                                 participating=bool(roles), overdue_days=max(0, overdue))
    if not rows:
        return []
    e = rd.Entry
    columns = [e.fields[key].as_string() for key in ('status','title','date','start','end','done_at')]
    entries = (db.query(e.project_id, e.id, e.kind, *columns)
               .filter(e.project_id.in_(rows), e.kind.in_(('stories','bugs','iterations','versions')))
               .order_by(e.id))
    latest = {}
    for pid, eid, kind, status, title, version_date, start, end, done_at in entries.yield_per(500):
        s = rows[pid]['stats']
        if kind == 'stories':
            s['pending'] += int(status in rd.INITIAL or status == '待拆分')
            s['testing'] += int(status == '测试中')
        elif kind == 'bugs':
            s['bugs'] += int(status != '已关闭')
        elif kind == 'iterations' and status == '进行中':
            s['active_iterations'].append(dict(id=eid, title=title, start=start, end=end))
        elif kind == 'versions' and status == '计划中':
            s['planned_versions'].append(dict(id=eid, title=title, date=version_date))
        elif kind == 'versions' and status == '已发布' and (done_at or '') >= latest.get(pid, ''):
            s['current_version'] = title
            latest[pid] = done_at or ''
    for row in rows.values():
        s = row['stats']
        active, planned = s['active_iterations'], s['planned_versions']
        active.sort(key=lambda i: i['end'])
        planned.sort(key=lambda v: v['date'])
        s.update(iterations=len(active), planned=len(planned))
        if active:
            s.update(iteration=active[0]['title'], iteration_end=active[0]['end'])
        if planned:
            s.update(planned_version=planned[0]['title'], planned_date=planned[0]['date'])
    return list(rows.values())
