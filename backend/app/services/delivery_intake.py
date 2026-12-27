"""Intake, support tickets and requirement reviews in the current delivery project."""
from datetime import date, timedelta
from urllib.parse import urlsplit

from . import delivery_review
from .delivery import DEV, Context, ProjectRequest, check, require_access


REQUEST_CATEGORIES = ('新功能', '体验优化', '规则调整')
TICKET_TYPES = ('权限', '数据修复', '导出迁移', 'OTA支持', '配置', '咨询', '其他')
PENDING_REVIEW = ('待评估', '待讨论')
DECISIONS = {'待讨论': '待讨论', '拒绝': '已拒绝', '通过': '已通过'}
STORY_FIELDS = {
    'title': '标题', 'description': '需求描述', 'criteria': '验收标准', 'priority': '优先级',
    'module': '模块', 'ui': '需要 UI', 'prd': 'PRD', 'prototype': '原型', 'design': '技术设计'
}


def _module(c: Context, default: str = '') -> str:
    name = c.text('module', limit=80) if 'module' in c.b else default
    check(name in c.p['modules'], '请选择当前工作区的模块')
    return name


def _entry(c: Context, source_bug: dict | None) -> dict:
    previous = c.get('requests') if c.op == 'request_edit' else None
    if previous:
        require_access(c.admin or c.uid == previous['creator'] or '产品' in c.roles())
        check(previous['status'] in ('待认领', *PENDING_REVIEW, '已通过'), '已拒绝或已拆分的需求不可编辑')
    # Only a server-side Bug conversion can carry another person's identity into a new record.
    original = previous or source_bug
    actual = original['reporter'] if original else c.uid
    reporter = c.num('reporter', actual)
    if source_bug or (c.uid != c.p['shared'] and '公共账号' not in c.roles()):
        require_access(reporter == actual)
    check(c.roles(reporter) and reporter != c.p['shared'] and '公共账号' not in c.roles(reporter),
          '实际提出人须为团队中的非公共账号成员')
    assignee = c.num('assignee', previous['assignee'] if previous else c.p['pm'])
    check(c.roles(assignee), '请选择团队内的负责人')
    fields = dict(title=c.text('title', limit=160), description=c.text('description'),
                  customer=c.text('customer', limit=120), expected=c.text('expected'),
                  assignee=assignee, reporter=reporter, priority=c.priority())
    if c.op == 'ticket_create':
        kind = c.text('type', limit=32) if 'type' in c.b else '其他'
        check(kind in TICKET_TYPES, '请选择有效的技术支持类型')
        return c.add('tickets', **fields, type=kind, module=_module(c, c.p['modules'][0]),
                     end=c.date('end') if c.b.get('end') else '', status='待处理', result='')

    shared = assignee == c.p['shared']
    check(shared or '产品' in c.roles(assignee), '请指派给产品或团队公共账号')
    category = c.text('category', limit=32) if 'category' in c.b else '新功能'
    check(category in REQUEST_CATEGORIES, '请选择新功能、体验优化或规则调整')
    fields.update(status='待认领' if shared else '待评估', category=category,
                  expected_date=c.date('expected_date') if c.b.get('expected_date') else '',
                  review_decision='', review_note='', reviewer=0, reviewed_at='')
    if previous:
        return c.update(previous, **fields)
    deadline = date.fromisoformat(c.now[:10]) + timedelta(days=5)
    return c.add('requests', **fields, review_due=deadline.isoformat())


def _request(c: Context, source_bug: dict | None) -> dict:
    if c.op in ('request_create', 'request_edit', 'ticket_create'):
        row = _entry(c, source_bug)
        action = {'request_create':'登记用户需求', 'request_edit':'编辑用户需求', 'ticket_create':'提交技术支持工单'}
        c.event(row, action[c.op], row['title'])
        return row
    if c.op == 'ticket_resolve':
        row = c.get('tickets')
        check(row['status'] == '待处理', '工单已经解决')
        require_access(row['assignee'] == c.uid)
        note = c.text('note')
        c.update(row, status='已解决', result=note, done_by=c.uid, done_at=c.now)
        c.event(row, '解决工单', note)
        return row

    row = c.get('requests')
    c.require('产品')
    if c.op == 'request_claim':
        check(row['status'] == '待认领', '只有待认领的需求可以认领')
        c.update(row, status='待评估', assignee=c.uid if '产品' in c.roles() else c.p['pm'])
        c.event(row, '认领需求')
        return row
    check(c.op == 'request_review', '未知的需求操作')
    check(row['status'] in PENDING_REVIEW, '当前需求已评估或尚未认领')
    require_access(c.uid == row['assignee'])
    decision, note = c.text('decision', limit=10), c.text('note')
    check(decision in DECISIONS, '请选择待讨论、拒绝或通过')
    c.update(row, status=DECISIONS[decision], review_decision=decision, review_note=note,
             reviewer=c.uid, reviewed_at=c.now, done_at=c.now if decision == '拒绝' else '')
    c.event(row, '产品评估 · ' + decision, note)
    return row


def _prototype(c: ProjectRequest) -> str:
    url = c.text('prototype', required=False, limit=1000)
    if url:
        try:
            parsed = urlsplit(url)
            valid = (parsed.scheme in ('http', 'https') and parsed.hostname
                     and not any(ch.isspace() for ch in url))
        except ValueError:
            valid = False
        check(valid, '原型链接须为完整的 http 或 https 地址')
    return url


def _story_fields(c: Context) -> dict:
    return dict(title=c.text('title', limit=160), description=c.text('description'),
                criteria=c.text('criteria'), priority=c.priority(), module=_module(c),
                ui=c.flag('ui', False), prd=c.text('prd', required=False),
                prototype=_prototype(c), design='', designer=0, status='草稿')


def _iteration(c: Context) -> dict:
    sprint = c.get('iterations', c.num('iteration_id'))
    check(sprint['status'] in ('未开始', '进行中'), '请选择未完成的迭代')
    if sprint['version_id']:
        check(c.get('versions', sprint['version_id'])['status'] != '已发布', '该版本已发布')
    return sprint


def _split_source(c: Context) -> dict:
    c.require('产品')
    request = c.get('requests', c.num('request_id'))
    check(request['status'] in ('待评估', '已通过', '已拆分'), '请先认领需求或通过产品评估')
    return request


def _link_request(c: Context, story: dict) -> None:
    request = _split_source(c)
    linked = story.get('linked_request_ids', [])
    check(request['id'] != story['request_id'] and request['id'] not in linked, '此用户需求已关联该研发需求')
    c.update(story, linked_request_ids=[*linked, request['id']])
    c.update(request)  # Refresh the activity date even when this request already has other stories.
    c.event(story, '关联用户需求', f"UR #{request['id']} {request['title']}")
    c.event(request, '关联已有研发需求', f"SR #{story['id']} {story['title']}")


def _split(c: Context) -> dict:
    request = _split_source(c)
    iteration_id = _iteration(c)['id'] if c.num('iteration_id') else 0
    story = c.add('stories', request_id=request['id'], linked_request_ids=[], iteration_id=iteration_id,
                  assignee=request['assignee'], plan_id=0, changes=0, **_story_fields(c))
    c.event(story, '创建研发需求', f"来自用户需求 #{request['id']} {request['title']}")
    c.event(request, '拆分研发需求', f"SR #{story['id']} {story['title']}")
    return story


def _revise(c: Context, story: dict) -> None:
    c.require('产品')
    check(not c.tasks(story['id']), '已有任务，请另行拆分需求，不能直接变更原需求')
    fields = _story_fields(c)
    note = c.text('note')
    changes = story['changes'] + 1
    diff = [f"{label}：{story[key]} → {fields[key]}" for key, label in STORY_FIELDS.items()
            if fields[key] != story[key]]
    delivery_review.changed(c, story)
    c.update(story, changes=changes, assignee=c.uid if '产品' in c.roles() else c.p['pm'], **fields)
    c.event(story, f'需求变更 · 第 {changes} 次', '\n'.join([note, *diff]))


def _plan(c: Context, story: dict) -> None:
    c.require('产品')
    sprint = _iteration(c)
    tasks = c.tasks(story['id'])
    check(all(t['status'] == '未开始' and not t['spent'] for t in tasks), '任务开始后不能移动迭代')
    check(all(sprint['start'] <= t['start'] <= t['end'] <= sprint['end'] for t in tasks),
          '已有任务日期超出新迭代范围，请先调整任务日期')
    c.update(story, iteration_id=sprint['id'])
    c.event(story, '迭代排期', f"迭代 #{sprint['id']} {sprint['title']}")


def _review(c: Context, story: dict) -> None:
    c.require('研发负责人')
    technical = c.op == 'story_tech'
    stage = '技术评审' if technical else '产品评审'
    check(story['status'] == '待' + stage, '当前阶段不能进行' + stage)
    passed, note = c.flag('passed'), c.text('note')
    if passed:
        status, owner = ('待拆分' if technical else '待技术设计'), c.p['lead']
    elif technical:
        status = '技术退回'
        owner = story['designer'] if c.roles(story['designer']) else c.p['lead']
    else:
        status = '产品退回'
        product = c.get('requests', story['request_id'])['assignee']
        owner = product if '产品' in c.roles(product) else c.p['pm']
    if story.get('review_round_id'):
        delivery_review.decide(c, story, status, passed, note)
        note = f"第 {story['review_round_id']} 轮，意见见评审记录"
    c.update(story, status=status, assignee=owner)
    c.event(story, stage + ('通过' if passed else '退回'), note)


def intake(c: Context, *, source_bug: dict | None = None) -> dict:
    if c.op.startswith(('request_', 'ticket_')):
        return _request(c, source_bug)
    if c.op == 'story_create':
        return _split(c)
    story = c.get('stories')
    check(story['status'] not in ('已验收', '已发布'), '已验收或发布的需求不可修改')
    if c.op == 'story_link_request':
        _link_request(c, story)
    elif c.op == 'story_edit':
        _revise(c, story)
    elif c.op == 'story_plan':
        _plan(c, story)
    elif c.op == 'story_submit':
        c.require('产品')
        check(story['status'] in ('草稿', '产品退回'), '当前需求不能提交产品评审')
        delivery_review.submit(c, story, _prototype(c))
        c.update(story, status='待产品评审', assignee=c.p['lead'])
        c.event(story, '提交产品评审', story['prd'])
    elif c.op in ('story_review', 'story_tech'):
        _review(c, story)
    elif c.op == 'story_design':
        c.require('研发负责人', *DEV)
        check(story['status'] in ('待技术设计', '技术退回'), '当前阶段不能提交技术设计')
        design = c.text('design')
        if story.get('review_round_id'):
            delivery_review.design(c, story, design)
            design = ''
        c.update(story, status='待技术评审', assignee=c.p['lead'], design=design, designer=c.uid)
        c.event(story, '提交技术设计', story['design'])
    else:
        check(False, '未知的研发需求操作')
    return story
