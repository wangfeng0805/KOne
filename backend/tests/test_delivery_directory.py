"""Member settings never contact ZenTao or grant project or platform rights."""
from test_core import client
from test_delivery import Project, URL


def test_member_info_persists_in_project_and_does_not_grant_privileges(client):
    p = Project(client, '人员维护')
    uid = str(p.qa)
    p.call('member_update', p.qa, team=' 票务 ', region='华东', leader=True,
           tracked=False, zentao='test.qa')
    visible = dict(team='票务', region='华东', leader=True, tracked=False)
    assert p.data()['project']['member_info'][uid] == dict(**visible, zentao='test.qa')
    assert client.get(URL, headers=p.qa_headers).json()['project']['member_info'][uid] == visible
    p.call('member_update', p.qa, headers=p.qa_headers, status=403)
    p.call('project_update', **p.project)
    assert p.data()['project']['member_info'][uid]['zentao'] == 'test.qa'
    assert p.data()['project']['roles'][uid] == ['测试']
    updated = dict(p.project, qa_map={}, roles={str(p.me):p.project['roles'][str(p.me)]})
    p.call('project_update', **updated)
    assert uid not in p.data()['project']['member_info']


def test_member_assignment_validation_and_stale_edits(client):
    p, other = Project(client, '一组'), Project(client, '二组')
    p.call('member_update', other.qa, status=422)
    for bad in ({'team': []}, {'tracked': 1}, {'region':'x'*81}, {'leader':'false'},
                {'zentao':'bad name'}, {'zentao':'a\nb'}, {'zentao':'a'*101}):
        p.call('member_update', p.qa, status=422, **bad)
    rev = p.revision
    p.call('member_update', p.qa, zentao='Staff.A')
    p.call('member_update', p.me, zentao='staff.a', status=422)
    assert client.post(URL,json=dict(op='member_update',id=p.qa,project_id=p.id,
                                   revision=rev,team='过期')).status_code==409
    assert p.data()['project']['member_info'][str(p.qa)]['team']==''
    other.call('member_update', other.qa, zentao='staff.a')
    p.call('project_update', **p.project, member_info={str(p.qa):{'leader':True}})
    assert p.data()['project']['member_info'][str(p.qa)]['zentao']=='Staff.A'


def test_operation_and_dispatch_flags_never_mutate_delivery_status(client):
    p = Project(client,'标记')
    p.ready()
    p.call('dispatch_lane', p.s, lane='前端C', skip=True, headers=p.qa_headers, status=403)
    for lane in ('产品验收','测试','运维'):
        p.call('dispatch_lane', p.s, lane=lane, skip=True, status=422)
    p.call('dispatch_lane', p.s, lane='前端C', skip=True)
    data = p.data()
    assert data['stories'][0]['skip_lanes']==['前端C']
    assert data['events'][-1]['op']=='dispatch_lane'
    p.call('dispatch_lane', p.s, lane='前端C', skip=False)
    assert not p.data()['stories'][0]['skip_lanes']
    t = p.task('后端')['id']
    p.call('dispatch_lane', p.s, lane='后端', skip=True, status=422)
    before = p.data()['tasks'][0]
    p.call('dispatch_mark', t, mark='暂不做', headers=p.qa_headers, status=403)
    p.call('dispatch_mark', t, mark='删除', status=422)
    for mark in ['暂不做','不再跟','']:
        p.call('dispatch_mark', t, mark=mark)
        after = p.data()['tasks'][0]
        assert after['dispatch_mark']==mark
        assert {k:after[k] for k in before}==before
    assert p.data()['events'][-1]['op']=='dispatch_mark'
    for lane in ['前端B','前端C']:
        p.call('dispatch_lane', p.s, lane=lane, skip=True)
    p.task('前端B')
    assert p.data()['stories'][0]['skip_lanes']==['前端C']
    p.finish(t)
    p.call('dispatch_mark', t, mark='暂不做', status=422)
    p.call('dispatch_mark', t, mark='不再跟', status=422)


def test_dispatch_cannot_remove_all_implementers_or_touch_other_projects(client):
    p, other = Project(client, '执行组'), Project(client, '隔离组')
    p.ready()
    p.call('dispatch_lane', p.s, lane='前端B', skip=True)
    p.call('dispatch_lane', p.s, lane='后端', skip=True)
    p.call('dispatch_lane', p.s, lane='前端C', skip=True, status=422)
    other.call('dispatch_lane', p.s, lane='前端B', skip=False, status=404)
    other.call('dispatch_mark', p.task('后端')['id'], mark='暂不做', status=404)
