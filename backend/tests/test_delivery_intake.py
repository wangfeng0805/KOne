"""Exercise intake through the project API with isolated actors and a temporary database."""
from datetime import date, timedelta

from test_core import client
from test_delivery import Project
from test_delivery_bugs import engine, project


REQUEST = dict(title='订单退款', customer='场馆', description='退款入口', expected='可退款', priority=2)
STORY = dict(title='退款接口', description='按订单退款', criteria='已退款不可重退', module='下单')


def test_assignment_deadlines_review_and_claim(project):
    ids, post, snapshot = project
    for reporter in (0, ids['shared'], ids['admin']):
        post('shared', 'request_create', reporter=reporter, denied=True, **REQUEST)
    post('shared', 'request_create', denied=True, **REQUEST)
    post('reporter', 'request_create', reporter=ids['pm'], denied=True, **REQUEST)
    post('dev', 'ticket_create', reporter=ids['reporter'], denied=True, **REQUEST)
    post('reporter', 'request_create', category='Bug', denied=True, **REQUEST)
    post('reporter', 'request_create', assignee=ids['dev'], denied=True, **REQUEST)
    ur = post('shared', 'request_create', assignee=ids['shared'], reporter=ids['reporter'],
              expected_date='2027-02-10', category='规则调整', **REQUEST)
    assert ur['status'] == '待认领'
    assert ur['expected_date'] == '2027-02-10'
    assert date.fromisoformat(ur['review_due']) == date.fromisoformat(ur['created'][:10]) + timedelta(days=5)
    post('pm', 'story_create', request_id=ur['id'], denied=True, **STORY)
    post('dev', 'request_claim', ur, denied=True)
    claimed = post('pm2', 'request_claim', ur)
    assert claimed['status'] == '待评估' and claimed['assignee'] == ids['pm2']
    post('pm', 'request_claim', ur, denied=True)
    post('pm', 'request_review', ur, decision='拒绝', note='其他产品', denied=True)
    post('pm2', 'request_review', ur, decision='拒绝', note=' ', denied=True)
    post('pm2', 'request_review', ur, decision='无效', note='未知结论', denied=True)
    pending = post('pm2', 'request_review', ur, decision='待讨论', note='待财务确认')
    assert pending['status'] == '待讨论' and pending['review_note'] == '待财务确认'
    post('pm2', 'story_create', request_id=ur['id'], denied=True, **STORY)
    rejected = post('pm2', 'request_review', ur, decision='拒绝', note='不在范围内')
    assert rejected['status'] == '已拒绝' and rejected['done_at']
    post('pm2', 'request_edit', ur, denied=True, **REQUEST)
    post('pm2', 'story_create', request_id=ur['id'], denied=True, **STORY)
    assert not snapshot()['stories']


def test_multiple_stories_and_review_history(project):
    ids, post, snapshot = project
    ur = post('reporter', 'request_create', **REQUEST)
    post('dev', 'request_edit', ur, denied=True, **REQUEST)
    ur = post('reporter', 'request_edit', ur, assignee=ids['pm2'], **REQUEST)
    assert ur['assignee'] == ids['pm2']
    ur = post('pm2', 'request_review', ur, decision='通过', note='业务审批完成')
    assert ur['status'] == '已通过' and ur['reviewer'] == ids['pm2']
    post('pm2', 'request_edit', ur, reporter=ids['pm2'], denied=True, **REQUEST)
    modified = post('pm2', 'request_edit', ur, **dict(REQUEST, expected='新增验收要求'))
    assert modified['status'] == '待评估' and modified['reporter'] == ids['reporter']
    assert not (modified['reviewer'] or modified['review_note'] or modified['review_decision'] or modified['reviewed_at'])
    assert modified['review_due'] == ur['review_due']
    post('pm2', 'request_review', modified, decision='通过', note='业务再次确认')
    post('dev', 'story_create', request_id=ur['id'], denied=True, **STORY)
    post('pm2', 'story_create', request_id=ur['id'], denied=True, **dict(STORY, module='无效模块'))
    story = post('pm2', 'story_create', request_id=ur['id'], **STORY)
    other = post('pm2', 'story_create', request_id=ur['id'], **dict(STORY, title='流水'))
    assert other['request_id'] == story['request_id'] == ur['id']
    post('pm2', 'request_edit', ur, denied=True, **REQUEST)
    post('pm2', 'story_submit', story, prd='', denied=True)
    post('pm2', 'story_submit', story, prd='规则', prototype='not-a-link', denied=True)
    post('lead', 'story_tech', story, passed=True, note='跳过产品评审', denied=True)
    post('pm2', 'story_submit', story, prd='规则', prototype='https://example.test/wireframe')
    post('lead', 'story_review', story, passed='false', note='无效结论', denied=True)
    post('lead', 'story_review', story, passed=True, note='通过')
    post('dev', 'story_design', story, design='第一版')
    returned = post('lead', 'story_tech', story, passed=False, note='补充幂等校验')
    assert returned['status'] == '技术退回' and returned['assignee'] == ids['dev']
    post('dev', 'story_design', story, design='第二版')
    post('lead', 'story_tech', story, passed=True, note='通过')
    revised = post('pm2', 'story_edit', story, note='业务口径更新', **dict(STORY, title='新版退款接口'))
    assert revised['status'] == '草稿' and not revised['design'] and revised['changes'] == 1
    data = snapshot()
    assert data['requests'][0]['status'] == '已拆分'
    assert any('业务口径更新' in e['note'] and '第二版' in e['note'] for e in data['events'])


def test_ticket_fields_and_resolution(project):
    ids, post, snapshot = project
    for fields in (dict(type='不支持'), dict(module='未知'), dict(end='2027-02-31')):
        post('reporter', 'ticket_create', denied=True, **REQUEST, **fields)
    t = post('reporter', 'ticket_create', type='OTA支持', module='发票', end='2027-05-01',
             assignee=ids['dev'], **REQUEST)
    assert t['end'] == '2027-05-01' and t['type'] == 'OTA支持' and t['module'] == '发票'
    post('admin', 'ticket_resolve', t, note='代为解决', denied=True)
    post('dev', 'ticket_resolve', t, note='', denied=True)
    done = post('dev', 'ticket_resolve', t, note='已恢复')
    assert done['result'] == '已恢复' and done['status'] == '已解决' and done['done_by'] == ids['dev']
    post('dev', 'ticket_resolve', t, note='重复提交', denied=True)
    assert not snapshot()['requests']


def test_planning_rejects_running_tasks_and_invalid_dates(project):
    ids, post, snapshot = project
    v = post('pm', 'version_create', title='1.1', date='2027-06-30')
    def sprint(name, start):
        return post('pm', 'iteration_create', version_id=v['id'], title=name, start=start,
                    end='2027-06-30', goal='交付退款')

    first = sprint('甲', '2027-06-01')
    second = sprint('乙', '2027-06-01')
    narrow = sprint('丙', '2027-06-20')
    ur = post('reporter', 'request_create', **REQUEST)
    story = post('pm', 'story_create', request_id=ur['id'], **STORY)
    post('dev', 'story_plan', story, iteration_id=first['id'], denied=True)
    post('pm', 'story_plan', story, iteration_id=first['id'])
    post('pm', 'story_submit', story, prd='退款需求文档')
    post('lead', 'story_review', story, passed=True, note='通过')
    post('dev', 'story_design', story, design='表结构')
    post('lead', 'story_tech', story, passed=True, note='通过')
    task = post('lead', 'task_create', story_id=story['id'], type='后端', title='接口',
                assignee=ids['dev'], size='小', start='2027-06-01', end='2027-06-10', estimate=8)
    post('pm', 'story_edit', story, note='已有任务', denied=True, **STORY)
    post('pm', 'story_plan', story, iteration_id=narrow['id'], denied=True)
    post('pm', 'story_plan', story, iteration_id=second['id'])
    post('pm', 'iteration_start', second)
    post('dev', 'task_log', task, hours=1, remaining=7, note='开始开发')
    post('pm', 'story_plan', story, iteration_id=first['id'], denied=True)
    assert snapshot()['stories'][0]['iteration_id'] == second['id']


def test_link_existing_story_respects_role_review_and_duplicate_rules(project):
    ids, post, snapshot = project
    primary = post('reporter', 'request_create', **REQUEST)
    story = post('pm', 'story_create', request_id=primary['id'], **STORY)
    ur = post('reporter', 'request_create', assignee=ids['shared'], **REQUEST)
    post('pm', 'story_link_request', story, request_id=primary['id'], denied=True)
    post('pm', 'story_link_request', story, request_id=ur['id'], denied=True)
    post('pm', 'request_claim', ur)
    post('pm', 'request_review', ur, decision='待讨论', note='未定')
    post('pm', 'story_link_request', story, request_id=ur['id'], denied=True)
    post('pm', 'request_review', ur, decision='通过', note='同一需求')
    post('lead', 'story_link_request', story, request_id=ur['id'], denied=True)
    post('pm', 'story_link_request', story, request_id=True, denied=True)
    linked = post('pm', 'story_link_request', story, request_id=ur['id'])
    assert linked['request_id'] == primary['id'] and linked['linked_request_ids'] == [ur['id']]
    post('pm', 'story_link_request', story, request_id=ur['id'], denied=True)
    post('pm', 'request_edit', ur, denied=True, **REQUEST)
    data = snapshot()
    assert len(data['stories']) == 1
    assert data['requests'][1]['status'] == '已拆分'
    events = [(e['target_id'], e['note']) for e in data['events'] if e['title'].startswith('关联')]
    assert len(events) == 2
    assert any(k == story['id'] and f"#{ur['id']}" in note for k, note in events)
    assert any(k == ur['id'] and f"#{story['id']}" in note for k, note in events)


def test_link_existing_story_is_project_local_and_follows_all_release_dates(client):
    a, b = Project(client, 'one'), Project(client, 'two')
    a.ready()
    b.ready()
    one = a.call('request_create', **REQUEST)['id']
    two = a.call('request_create', **REQUEST)['id']
    extra = a.call('story_create', request_id=two, **dict(STORY, module='财务'))
    a.call('story_link_request', b.s, request_id=one, status=404)
    a.call('story_link_request', a.s, request_id=b.request, status=404)
    a.call('story_link_request', a.s, request_id=one)
    linked = a.call('story_link_request', a.s, request_id=two)
    assert linked['linked_request_ids'] == [one, two] and linked['request_id'] == a.request
    dev = a.task('后端')['id']
    qa = a.task('测试', a.qa)['id']
    a.finish(dev)
    a.finish(qa, True)
    a.finish(a.data()['tasks'][-1]['id'])
    late = a.call('request_create', **REQUEST)['id']
    a.call('story_link_request', a.s, request_id=late, status=422)
    a.call('iteration_finish', a.it, note='复盘')
    a.call('version_release', a.v, note='已发布')
    a.call('story_link_request', a.s, request_id=late, status=422)
    a.call('story_link_request', extra['id'], request_id=one, status=422)
    rows = {r['id']: r for r in a.data()['requests']}
    assert rows[one]['status'] == rows[a.request]['status'] == '已发布'
    assert rows[one]['done_at'] and rows[two]['status'] == '已拆分' and not rows[two]['done_at']
    assert rows[late]['status'] == '待评估'
