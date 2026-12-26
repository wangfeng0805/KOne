"""Independent sprint planning and explicit version membership, through the real API."""
from test_core import client
from test_delivery import Project
from test_delivery_bugs import engine, project
from test_delivery_intake import REQUEST, STORY


SPRINT = dict(title='退款第一轮', start='2027-04-01', end='2027-04-24', goal='完成原路退款')


def test_sprint_without_version_accepts_stories_and_promises(project):
    _, post, snapshot = project
    post('qa', 'iteration_create', denied=True, **SPRINT)
    post('lead', 'iteration_create', denied=True, **dict(SPRINT, end='2027-03-31'))
    sprint = post('lead', 'iteration_create', **SPRINT)
    assert sprint['version_id'] == 0 and snapshot()['versions'] == []
    post('lead', 'iteration_promise', sprint, promised='2027-04-30', denied=True)
    post('pm', 'iteration_promise', sprint, promised='2027-04-30')
    post('lead', 'iteration_start', sprint)
    req = post('pm', 'request_create', **REQUEST)
    post('pm', 'story_create', request_id=req['id'], iteration_id=sprint['id'], **STORY)
    other = post('pm', 'story_create', request_id=req['id'], **dict(STORY, title='撤销退款'))
    post('pm', 'story_plan', other, iteration_id=sprint['id'])
    state = snapshot()
    assert state['iterations'][0]['status'] == '进行中'
    assert state['iterations'][0]['promised'] == '2027-04-30'
    assert [s['iteration_id'] for s in state['stories']] == [sprint['id'], sprint['id']]
    assert not state['versions']


def test_sprint_version_changes_check_scope_roles_dates_and_history(project):
    _, post, snapshot = project
    sprint = post('pm', 'iteration_create', version_id=0, **SPRINT)
    early = post('pm', 'version_create', title='A', date='2027-04-23')
    first = post('pm', 'version_create', title='B', date='2027-04-24')
    second = post('pm', 'version_create', title='C', date='2027-04-25')
    post('lead', 'iteration_create', version_id=early['id'], denied=True, **SPRINT)
    for invalid in [early['id'], True, -1, '0', sprint['id']]:
        post('lead', 'iteration_version', sprint, version_id=invalid, denied=True)
    post('qa', 'iteration_version', sprint, version_id=first['id'], denied=True)
    linked = post('lead', 'iteration_version', sprint, version_id=first['id'])
    assert linked['version_id'] == first['id']
    post('lead', 'iteration_start', sprint)
    post('pm', 'iteration_version', sprint, version_id=second['id'])
    post('pm', 'iteration_version', sprint, denied=True)  # no implicit unlink
    assert snapshot()['iterations'][0]['version_id'] == second['id']
    unlinked = post('lead', 'iteration_version', sprint, version_id=0)
    assert unlinked['version_id'] == 0 and unlinked['status'] == '进行中'
    history = [e for e in snapshot()['events'] if e['op']=='iteration_version' and e['target_id']==sprint['id']]
    assert len(history) == 3 and 'B' in history[1]['note'] and 'C' in history[1]['note']


def test_release_only_applies_to_assigned_sprints_and_locks_their_versions(client):
    p = Project(client, 'sprint_scope')
    p.ready()
    p.call('iteration_version', p.it, version_id=0)
    dev = p.task('后端')
    qa = p.task('测试', p.qa)
    p.finish(dev['id'])
    p.finish(qa['id'], True)
    p.finish(p.data()['tasks'][-1]['id'])
    p.call('iteration_finish', p.it, note='退款已验收')
    p.call('version_release', p.v, note='不允许空版本', status=422)
    another = Project(client, 'sprint_other')
    foreign = another.call('version_create', title='V2', date='2027-05-01')
    p.call('iteration_version', p.it, version_id=foreign['id'], status=404)
    p.call('iteration_version', p.it, version_id=p.v)
    other = p.call('iteration_create', **dict(SPRINT, title='独立迭代'))
    p.call('version_release', p.v, note='发布退款')
    p.call('iteration_version', p.it, version_id=0, status=422)
    p.call('iteration_version', other['id'], version_id=p.v, status=422)
    p.call('iteration_promise', p.it, promised='2027-04-22', status=422)
    state = p.data()
    assert state['stories'][0]['status'] == '已发布'
    assert [it['version_id'] for it in state['iterations']] == [p.v, 0]
