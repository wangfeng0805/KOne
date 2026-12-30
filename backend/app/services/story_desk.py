"""Role-specific summaries of local delivery records. No PRD or test plan content here."""
import re
import unicodedata

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..models import User
from . import panorama, delivery as rd, delivery_patrol, desk_delivery as desk, delivery_risk


def section(question: str) -> str:
    if re.search(r'复核待办|待我复核|我.{0,5}需要复核', question) and '用例' not in question:
        return 'inbox'
    if re.search(r'变更复核|协同复核|复核记录|影响复核', question):
        return 'checks'
    if re.search(r'验收(依据|证据|缺口|准备|结果核对)|能否验收|能验收|可以验收|符合验收|满足验收|核对验收', question):
        return 'criteria'
    if re.search(r'变更影响|影响分析|重画|改版.{0,10}页面|设计稿.{0,8}(?:变更|变化|影响)|重新确认设计|'
                 r'(?:评审|检查|核对).{0,5}(?:prd|产品需求文档)|(?:prd|设计稿).{0,9}(?:差异|影响|改动|评审|变了)', question, re.I):
        return 'changes'
    if re.search(r'需求全景|需求上下文|交付全景|需求全貌', question):
        return 'overview'
    return ''


def _item(pid: int, name: str, row: rd.Entry) -> dict:
    f = row.fields
    return dict(project_id=pid, project=name, kind='stories', id=row.id,
                title=f.get('title') or '未命名需求', status=f.get('status', ''),
                detail=' · '.join(filter(None, [f.get('module'), f.get('status'), (f.get('updated') or '')[:10]])))


def _scope(db: Session, user: User, project_id: int):
    teams = {p['id']:desk._team_name(p) for p in panorama.teams_for(db, user)}
    if project_id and project_id not in teams:
        raise HTTPException(403, '团队不可见，请重新选择。')
    query = db.query(rd.Entry).filter(rd.Entry.kind == 'stories',
                                       rd.Entry.project_id.in_([project_id] if project_id else list(teams)))
    return teams, query


def catalog(db: Session, user: User, project_id: int = 0, q: str = '', offset: int = 0) -> dict:
    teams, query = _scope(db, user, project_id)
    text = unicodedata.normalize('NFKC', q).strip()
    if text:
        ref = re.fullmatch(r'(?:SR[- ]?|#\s*)?(\d+)', text, re.I)
        if ref:
            number = int(ref[1])
            query = query.filter(rd.Entry.id == (number if 0 < number < 2**31 else -1))
        else:
            query = query.filter(rd.Entry.fields['title'].as_string().icontains(text, autoescape=True))
    total = query.count()
    rows = query.order_by(rd.Entry.fields['updated'].as_string().desc().nulls_last(),
                          rd.Entry.id.desc()).offset(offset).limit(30)
    return dict(teams=[dict(id=i, name=n) for i,n in teams.items()], total=total,
                items=[_item(r.project_id, teams[r.project_id], r) for r in rows])


def overview(db: Session, user: User, project_id: int, story_id: int) -> dict:
    team = db.get(rd.Project, project_id)
    rd.require_access(team and (user.role == 'admin' or team.settings['roles'].get(str(user.id))))
    p = team.data()
    row = db.query(rd.Entry).filter_by(project_id=project_id, kind='stories', id=story_id).first()
    if not row:
        raise HTTPException(404, '该研发需求不在当前团队中。')
    story = row.fields
    records, plans = desk._load(db, [p], 'panorama')
    data = records[project_id]
    members = [int(uid) for uid in p['roles'] if str(uid).isdecimal()]
    names = {u.id:u.display_name or u.username for u in db.query(
        User.id,User.username,User.display_name).filter(User.id.in_(members))}
    roles = p['roles'].get(str(user.id), [])
    tasks = [t for t in data['tasks'] if t.get('story_id') == story_id]
    bugs = [b for b in data['bugs'] if b.get('story_id') == story_id and b.get('category') == '迭代']
    parents = {story.get('request_id'), *story.get('linked_request_ids', [])}
    sources = [r for r in data['requests'] if r['id'] in parents]
    sprint = next((i for i in data['iterations'] if i['id']==story.get('iteration_id')), {})
    version = next((v for v in data['versions'] if v['id']==sprint.get('version_id')), {})
    risk = None
    if version.get('status') == '计划中':
        versions = delivery_risk.assess(p, data, plans, delivery_patrol.now().date())['versions']
        risk = next((v for v in versions if v['id']==version['id']), None)
    links = []

    def add(kind: str, record: dict, extra: str = '') -> None:
        if not record:
            return
        owner = names.get(record.get('assignee'), '')
        detail = ' · '.join(filter(None, (record.get('type'),record['status'],owner,extra)))
        links.append(dict(desk._card(p,kind,record,detail),status=record['status'],
                          subtype=record.get('type',''),mine=record.get('assignee')==user.id))

    for r in sources:
        add('requests', r, '期望 '+r['expected_date'] if r.get('expected_date') else '')
    for t in tasks:
        add('tasks', t, '截止 '+t['end'] if t.get('end') else '')
    for b in bugs:
        add('bugs', b, b.get('severity',''))
    add('iterations', sprint, '承诺 '+sprint['promised'] if sprint.get('promised') else '')
    schedule = '尚未关联发布版本'
    if version:
        schedule = ('实际发布 '+(version.get('done_at','')[:10] or '未登记') if version['status']=='已发布'
                    else '目标发布 '+(version.get('date') or '未排期'))
        add('versions', version, schedule)
    pending = [t for t in tasks if t['status']!='已完成']
    ui = [t for t in tasks if t.get('type')=='UI']
    defects = [b for b in bugs if b['status']!='已关闭']
    done = len(tasks)-len(pending)
    follow = [item for item in (*pending,*defects) if item.get('assignee')==user.id]

    def status(rows: list, fallback: str) -> str:
        return '、'.join(f"#{r['id']} {r['status']}（{names.get(r.get('assignee')) or '待核对'}）"
                        for r in rows[:5]) or fallback

    owner = names.get(story.get('assignee')) or '待核对'
    dev = [t for t in tasks if t.get('type') in rd.DEV]
    testing = [t for t in tasks if t.get('type')=='测试']
    views = {
        '项目': f"{len(sources)} 条来源需求 · {schedule} · 当前跟进 {owner}。"
               + (f"还有 {len(pending)} 项任务和 {len(defects)} 个迭代缺陷待处理。" if tasks else "尚未拆分任务。"),
        '产品': f"当前阶段为{story.get('status') or '待核对'}，请核对评审版本和验收依据。"
                + ('有设计待产品确认。' if any(t['status']=='待设计确认' for t in ui) else ''),
        '研发': '开发任务 '+status(dev, '尚未拆分')+'。未关闭迭代缺陷 '+status(defects,'暂无'),
        'UI': '设计任务 '+status(ui, '待设计师领取' if story.get('ui') else '未要求 UI 设计')
              +'。请结合评审版本核对受影响的页面与交互。',
        '测试': '测试任务 '+status(testing,'尚未创建')+f'。还有 {len(defects)} 个迭代缺陷未关闭，逐条核对验收依据。',
        '发版': schedule+(' · 版本整体'+risk['level'] if risk else '')+'。请到原版本核对发布记录和条件。',
        '管理': f"当前经办 {owner}，{len([t for t in pending if t.get('assignee') not in names])} 项未完任务待核对执行人。"
    }
    aliases = {'项目管理员':'管理','研发负责人':'研发',**{r:'研发' for r in rd.DEV}}
    preferred = next((aliases.get(r,r) for r in roles if aliases.get(r,r) in views),
                     '管理' if user.role=='admin' else '项目')
    return dict(story=_item(project_id, desk._team_name(p), row),roles=roles,views=views,
                preferred=preferred,links=links,done=done,total=len(tasks),mine=len(follow),open_bugs=len(defects),
                schedule=schedule,risk=risk,project_revision=p['revision'])


def answer(db: Session, user: User, q: str, context: dict, library_id: int = 0) -> dict:
    view = section(q) or 'overview'
    result = dict(items=[],total=0,context={},section=view,action='panorama')
    if view=='inbox':
        return dict(result,answer='查看分配给你的变更复核事项。')
    tracker = re.search(r'禅道|zentao|chandao|story-?view-', q, re.I)
    ur = re.search(r'用户需求|\bUR[- ]?\d+', q, re.I)
    sr = re.search(r'研发需求|\bSR[- ]?\d+', q, re.I)
    if re.search(r'bug-view-|(?:bug|任务|缺陷)\s*#', q, re.I):
        return dict(result,action='',answer='需求、Bug 和任务各自编号，请使用需求编号查询。')

    def unified(needle='', project_id=0):
        source = 'zentao' if tracker else 'local' if '本地' in q else 'linked' if '已关联' in q else 'all'
        quick = next((value for label,value in [('已发布','released'),('待处理','pending'),
                     ('进行中','active'),('我的','mine')] if label in q),'all')
        params = dict(q=needle,source=source,kind='UR' if ur else 'SR' if sr else 'all',quick=quick)
        page = panorama.catalog(db,user,library_id,project_id,**params)
        total = page['total']
        if tracker and not page['can_qa']:
            return dict(result,action='',answer='当前账号或用例库无法查看禅道需求，请核对用例库和测试权限。')
        message = f'当前范围内有 {total} 条需求，请按来源、团队或需求类型选择。'
        if not total:
            message = '当前可见范围未找到匹配的需求，请核对来源、编号和用例库。'
        elif needle and total>1:
            message = f'匹配到 {total} 条需求，请核对来源和编号后选择。'
        return dict(result,total=total,answer=message,panorama_query=params,
                    context={'project_id':project_id} if project_id else {})

    refs = set(re.findall(r'(?:#|(?:SR|UR)[- ]?|story-?view-|需求(?:编号)?\s*)\s*(\d+)', q, re.I))
    if view=='overview':
        title = re.search(r'[「“《"]([^」”》"]{1,160})[」”》"]',q)
        if tracker or ur or re.search('全部|所有|列表|哪些需求|已关联|已发布|进行中|待处理|我的',q) or (
                refs and not sr and '本地' not in q) or title:
            return unified(next(iter(refs)) if len(refs)==1 else title[1].strip() if title else '')
    if tracker or ur:
        return dict(result,action='',answer='评审和验收明细需要在本地研发需求中查看。')
    pid = context.get('project_id',0)
    try:
        teams, query = _scope(db, user, pid)
    except HTTPException as exc:
        if exc.status_code!=403:
            raise
        return dict(result,action='',answer='当前团队不可见，请清除范围再选择。')

    def choose():
        if view=='overview':
            return unified(project_id=pid)
        return dict(result,context={'project_id':pid} if pid else {},
                    answer=f"可查看 {query.count()} 条研发需求，请按团队、标题或本地编号选择。")

    if len(refs)>1 or (not refs and re.search('全部|所有|列表|哪些需求',q)):
        return choose()
    number = None
    if refs:
        number = int(refs.pop())
        row = query.filter(rd.Entry.id == (number if 0 < number < 2**31 else -1)).first()
    else:
        # Match literal titles across all visible pages. Never let a previous selection
        # win over an explicit title or resolve a multi-match by display order.
        title = func.lower(rd.Entry.fields['title'].as_string())
        quoted = re.findall(r'[「“《"]([^」”》"]+)[」”》"]', q)
        if quoted:
            matches = query.filter(title.in_([t.strip().lower() for t in quoted])).limit(2).all()
        else:
            text = q.lower()
            matches = query.filter(func.length(title)>=2,func.replace(text,title,'')!=text).limit(2).all()
        if len(matches)>1:
            return choose()
        if matches or quoted:
            row = matches[0] if matches else None
        elif context.get('kind')=='stories' and context.get('id'):
            row = query.filter(rd.Entry.id==context['id']).first()
        else:
            return choose()
    if not row:
        if view=='overview' and sr and '本地' not in q and number is not None:
            return unified(str(number))
        return dict(result,action='',answer='当前范围未找到该研发需求，请核对团队、本地编号和权限。')
    item = _item(row.project_id, teams[row.project_id], row)
    scope = dict(project_id=row.project_id,kind='stories',id=row.id)
    return dict(result,items=[item],total=1,context=scope,
                answer=f"已定位研发需求 #{item['id']} {item['title']} · {item['status']}。")
