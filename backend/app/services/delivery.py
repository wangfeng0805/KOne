"""Product and delivery workspaces. Changes and their history share one revision."""
from datetime import date, datetime, timedelta, timezone
from math import isfinite

from fastapi import HTTPException
from sqlalchemy import ForeignKey, JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base
from ..domain.product_catalog import PRODUCT_CATEGORY, canonical_product
from ..models import FeatureSpec, Module, User, TestPlan
from ..ai_platform.registry import visible


class Project(Base):
    __tablename__ = "rd_projects"
    __table_args__ = (UniqueConstraint("product", "title"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    product: Mapped[str] = mapped_column(String(100))
    title: Mapped[str] = mapped_column(String(100))
    settings: Mapped[dict] = mapped_column(JSON)
    revision: Mapped[int] = mapped_column(default=1)
    __mapper_args__ = {"version_id_col": revision}

    def data(self):
        from .delivery_products import PRODUCT_TITLE
        # Upgrade legacy workspaces on read. Keep all ledger keys, revisions and access boundaries.
        kind = self.settings.get('kind', 'product' if self.title == PRODUCT_TITLE else 'delivery')
        return dict(self.settings, id=self.id, product=self.product, title=self.title, revision=self.revision,
                    kind=kind, products=self.settings.get('products', [self.product]),
                    library_id=self.settings.get('library_id', 0))


class Entry(Base):
    __tablename__ = "rd_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("rd_projects.id"), index=True)
    kind: Mapped[str] = mapped_column(String(24))
    fields: Mapped[dict] = mapped_column(JSON)


KINDS = ('requests', 'tickets', 'stories', 'iterations', 'versions', 'tasks', 'bugs', 'logs', 'events')
ROLES = ('产品','研发负责人','前端B','前端C','后端','测试','UI','项目组','商务','发版','项目管理员','公共账号')
DEV = ('后端','前端B','前端C')
INITIAL = ('草稿','待产品评审','产品退回','待技术设计','待技术评审','技术退回')


def check(condition, msg):
    if not condition:
        raise HTTPException(422, msg)


def require_access(condition):
    if not condition:
        raise HTTPException(403, "当前账号无权操作，请核对团队成员、岗位和指派人")


def can_qa(db, user):
    return not visible(db, user).get('kasiqa', {}).get('planned', True)


def product_groups(db, user) -> dict[str, list[str]]:
    """Same product sources as the PRD tree, without loading documents or module details."""
    names = set(PRODUCT_CATEGORY)
    if user.role == 'admin' or can_qa(db, user):
        roots = db.query(Module.name).filter(Module.parent_id.is_(None))
        for (raw,) in roots.union(db.query(FeatureSpec.product)):
            name = canonical_product(raw)
            if name and len(name) <= 100 and '\x00' not in name:
                names.add(name)
    groups = {'标准产品': [], '定制': [], '其他': []}
    for name in sorted(names, key=lambda n: (n.casefold(), n)):
        groups[PRODUCT_CATEGORY.get(name, '其他')].append(name)
    return groups


def plans(db, plan_id=0):
    q = db.query(TestPlan).filter(TestPlan.status.in_(('active', 'completed')))
    if plan_id:
        q = q.filter_by(id=plan_id).with_for_update()
    from .test_plans import plan_case_counts
    rows = q.order_by(TestPlan.id.desc()).all()
    counts = plan_case_counts(db, [p.id for p in rows])
    return [dict(id=p.id, title=p.name, library_id=p.library_id, version=p.version,
                 product=p.product, **counts[p.id]) for p in rows]


def check_plan(db, plan_id):
    if plan_id:
        rows = plans(db, plan_id)
        check(rows and rows[0]['total'] and rows[0]['passed'] == rows[0]['total'],
              "关联测试计划须有效且至少有一条用例，所有用例通过后才能继续")


class ProjectRequest:
    """Validate project membership, revision and form fields without loading the ledger."""

    check = staticmethod(check)

    def __init__(self, db, user, body, project=None):
        self.db, self.user, self.b = db, user, body
        self.op = self.text('op', limit=40)
        self.uid, self.admin = user.id, user.role == 'admin'
        self.now = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')[:19]
        self.p = project.data() if project else {}
        if project:
            require_access(self.admin or self.roles())
            if self.num('revision') != project.revision:
                raise HTTPException(409,"工作区已更新，请刷新后核对变更再提交")

    def roles(self, uid=None):
        return self.p['roles'].get(str(self.uid if uid is None else uid), [])

    def require(self, *roles):
        require_access(self.admin or set(roles).intersection(self.roles()))

    def owner(self, uid):
        require_access(self.admin or self.uid == uid)

    def text(self, field, required=True, limit=4000):
        v = self.b.get(field, '')
        check(isinstance(v, str) and len(v) <= limit and '\x00' not in v, f"请检查 {field} 文本，最多 {limit} 字")
        check(not required or v.strip(), f"请补充必填内容（{field}）")
        return v.strip()

    def num(self, field, default=0):
        v = self.b.get(field, default)
        check(type(v) is int and 0 <= v < 2**31, f"请检查选项或编号（{field}）")
        return v

    def flag(self, key, default=None):
        v = self.b.get(key, default)
        check(type(v) is bool, "请选择有效的处理结果")
        return v

    def hours(self, key, allow_zero=False):
        v = self.b.get(key)
        check(type(v) in (int, float) and 0 <= v <= 100000 and isfinite(v) and
              (allow_zero or v > 0) and round(v,2)==v, "工时最多保留两位小数，请检查填写范围")
        return v

    def date(self, key):
        value = self.text(key, limit=10)
        try:
            parsed = date.fromisoformat(value)
        except ValueError:
            raise HTTPException(422, "请填写正确的日期") from None
        check(parsed.isoformat() == value, "请填写正确的日期")
        return value

    def priority(self):
        value = self.num('priority', 2)
        check(value in range(1,5), "请选择 P1 至 P4")
        return value


class Context(ProjectRequest):
    """Delivery commands need the complete mutable ledger to enforce cross-entry rules."""

    def __init__(self, db, user, body, project=None):
        super().__init__(db, user, body, project)
        self.rows = {}
        self.data = {k:{} for k in KINDS}
        if project:
            for e in db.query(Entry).filter(Entry.project_id == project.id, Entry.kind != 'events').order_by(Entry.id):
                self.rows[e.id] = e
                self.data[e.kind][e.id] = dict(e.fields, id=e.id)

    def all(self, kind):
        return list(self.data[kind].values())

    def get(self, kind, id=None):
        row = self.data[kind].get(self.num('id') if id is None else id)
        if not row:
            raise HTTPException(404,"未找到当前工作区下的关联记录")
        return row

    def add(self, kind, **fields):
        data = dict(creator=self.uid,created=self.now,updated=self.now,assignee=0,status='',done_at='')
        data.update(fields)
        e = Entry(project_id=self.p['id'],kind=kind,fields=data)
        self.db.add(e)
        self.db.flush()
        self.rows[e.id] = e
        row = dict(data, id=e.id)
        self.data[kind][e.id] = row
        return row

    def update(self, record, **fields):
        e = self.rows[record['id']]
        record.update(fields, updated=self.now)
        e.fields = {k:v for k,v in record.items() if k!='id'}
        return record

    def event(self, record, title, note=''):
        self.add('events',target_id=record['id'],title=title,note=note,op=self.op,
                 status=record.get('status',''),assignee=record.get('assignee',0))

    def tasks(self, sid):
        return [t for t in self.all('tasks') if t['story_id']==sid]

    def blocked(self, sid):
        return any(b['story_id']==sid and b['category']=='迭代' and b['status']!='已关闭'
                   for b in self.all('bugs'))


def configure(c, project):
    if project:
        c.require('项目管理员')
    else:
        require_access(c.admin)
    roles = c.b.get('roles')
    users = {str(u.id) for u in c.db.query(User.id)}
    check(isinstance(roles,dict) and roles and roles.keys() <= users,"请选择已有账号")
    for jobs in roles.values():
        check(isinstance(jobs,list) and jobs and all(x in ROLES for x in jobs),"请选择有效项目角色")
    scope = {key:c.num(key) for key in ('pm','lead','release','shared')}
    for key,role in [('pm','产品'),('lead','研发负责人'),('release','发版'),('shared','公共账号')]:
        if key=='shared' and not scope[key]:
            continue
        check(role in roles.get(str(scope[key]),[]), f"请为{role}分配相应角色")
    modules = c.b.get('modules')
    check(isinstance(modules,list) and 0 < len(modules) <= 200 and all(
        isinstance(m,str) and m.strip()==m and 0<len(m)<=80 and '\x00' not in m for m in modules)
        and len(set(modules))==len(modules),"请填写不重复的模块名称")
    qa_map = c.b.get('qa_map',{})
    check(isinstance(qa_map,dict) and all(m in modules and type(uid) is int and
          '测试' in roles.get(str(uid),[]) for m,uid in qa_map.items()),"请核对各模块的测试分工")
    title, product = c.text('title',limit=100), c.text('product',limit=100)
    from .delivery_products import workspace_settings
    scope.update(workspace_settings(c, product, title))
    if project:
        for kind in ('stories','tasks','requests','tickets','bugs'):
            for row in c.all(kind):
                if row['status'] in ('已关闭','已发布','已解决','已拆分','已拒绝'):
                    continue
                if row['status']=='已完成' and (kind!='tasks' or
                   c.get('stories',row['story_id'])['status'] in ('已验收','已发布')):
                    continue
                if row.get('module'):
                    check(row['module'] in modules, "进行中的需求或 Bug 仍引用该模块")
                for field in ('assignee','reporter','fixer'):
                    who = row.get(field)
                    if who:
                        new = roles.get(str(who),[])
                        check(new and (kind!='bugs' or set(c.roles(who)) <= set(new)),
                              "请先处理未结事项，再移除相关人员或岗位")
                if kind=='tasks':
                    job = '产品' if row['type']=='产品验收' else row['type']
                    check(job in roles[str(row['assignee'])], "未完成任务仍需要此岗位")
                if kind=='bugs' and row['category']=='线上生产' and row['source']=='项目组':
                    check(scope['shared']==c.p['shared'], "请先处理项目组提交的生产 Bug，再变更公共账号")
        for version in c.all('versions'):
            previous = version['assignee']
            if version['status'] == '计划中' and previous != scope['release']:
                c.update(version, assignee=scope['release'])
                c.event(version, '变更版本发版人', f"#{previous} → #{scope['release']}")
    else:
        project = Project()
        c.db.add(project)
    project.title,project.product = title,product
    # Retain directory information for existing accounts only. An older project
    # editor must not reset a member's stats preference or bypass validation.
    info = {uid: value for uid, value in c.p.get('member_info', {}).items() if uid in roles}
    project.settings = dict(scope,roles=roles,modules=modules,qa_map=qa_map,member_info=info)
    return project


def update_member(c, project):
    c.require('项目管理员')
    uid = str(c.num('id'))
    check(uid in c.p['roles'], "请选择当前项目成员")
    directory = dict(c.p.get('member_info', {}))
    old = directory.get(uid, {})
    def field(key, limit):
        return c.text(key, False, limit) if key in c.b else old.get(key, '')
    account = field('zentao', 100)
    if account:
        check(account.isprintable() and not any(ch.isspace() for ch in account),
              "禅道账号不能包含空格或控制字符")
        check(all(k == uid or v.get('zentao', '').casefold() != account.casefold()
                  for k, v in directory.items()), "此禅道账号已关联其他项目成员")
    shared = '公共账号' in c.p['roles'][uid] or int(uid) == c.p.get('shared')
    tracked = c.flag('tracked', old.get('tracked', True))
    directory[uid] = dict(team=field('team',80), region=field('region',80), zentao=account,
                          leader=c.flag('leader',old.get('leader',False)),
                          tracked=tracked and not shared)
    project.settings = dict(project.settings, member_info=directory)
    return dict(id=int(uid), **directory[uid])


def dispatch(c):
    """Display-only decisions must not change task dates, effort or approval gates."""
    c.require('研发负责人', '项目管理员')
    if c.op == 'dispatch_lane':
        row = c.get('stories')
        check(row['status'] in ('待拆分','开发中'), '请在拆分任务或开发时调整所需岗位')
        lane = c.text('lane')
        check(lane in DEV, '测试、验收和设计按流程要求安排')
        check(not any(t['type']==lane for t in c.tasks(row['id'])), '已有任务的岗位不能标为不需要')
        skipped = set(row.get('skip_lanes', []))
        if c.flag('skip'):
            skipped.add(lane)
        else:
            skipped.discard(lane)
        check(not skipped.issuperset(DEV), '至少保留一个开发岗位')
        row['skip_lanes'] = sorted(skipped)
        note = lane + (' · 不需要' if lane in skipped else ' · 恢复待拆分')
    else:
        e = c.rows.get(c.num('id'))
        if not e or e.kind not in ('tasks','bugs'):
            raise HTTPException(404, '请在当前项目选择任务或 Bug')
        row = c.get(e.kind)
        check('mark' in c.b, '请选择分流标记')
        mark = c.text('mark', required=False)
        check(mark in ('','暂不做','不再跟'), '请选择有效的分流标记')
        check(not mark or row['status'] not in ('已完成','已关闭'), '已完成任务和已关闭 Bug 无需分流')
        row['dispatch_mark'] = mark
        note = mark or '恢复跟进'
    c.rows[row['id']].fields = {k:v for k,v in row.items() if k!='id'}
    c.event(row,'更新分流标记',note)
    return row


def apply_entry(c):
    """Apply the same transition and derived statuses for both task entry points."""
    result = act(c)
    if c.op not in ('comment','dispatch_mark','dispatch_lane'):
        from .delivery_work import recalculate
        recalculate(c)
    return result


def act(c):
    if c.op in ('dispatch_lane','dispatch_mark'):
        return dispatch(c)
    if c.op.startswith('bug_'):
        from .delivery_bugs import handle
        return handle(c)
    if c.op == 'comment':
        e = c.rows.get(c.num('id'))
        if not e or e.kind in ('events','logs'):
            raise HTTPException(404,"未找到记录")
        row=c.get(e.kind)
        c.event(row,'评论',c.text('note'))
        return row
    from .delivery_work import action
    return action(c)
