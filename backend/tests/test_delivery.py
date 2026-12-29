"""Real HTTP workflow, no external APIs or production records."""
import pytest
from test_core import client
from app.db import SessionLocal
from app.models import User
from app.services.auth import create_token

URL = '/api/delivery'
def member(name):
    with SessionLocal() as db:
        u = User(username=name, password_hash='-', display_name=name)
        db.add(u)
        db.flush()
        token = create_token(u)
        uid = u.id
        db.commit()
        return uid, {'Authorization':'Bearer '+token}


class Project:
    def __init__(self, client, title):
        self.client = client
        self.me = client.get(URL).json()['me']
        self.qa, self.qa_headers = member('qa_'+title)
        self.project = dict(title=title, product='门票票务系统', pm=self.me, lead=self.me, release=self.me,
                 shared=0, modules=['财务'], qa_map={'财务':self.qa},
                 roles={str(self.me):['项目管理员','产品','研发负责人','后端','前端B','UI','发版'],
                        str(self.qa):['测试']})
        self.id = self.call('project_create', **self.project)['id']

    def call(self, op, id=0, *, status=200, headers=None, **fields):
        r = self.client.post(URL, json=dict(op=op, project_id=getattr(self,'id',0),
            revision=getattr(self,'revision',0), id=id, **fields), headers=headers or {})
        assert r.status_code == status, (op, r.text)
        if status == 200:
            self.revision = r.json()['revision']
            return r.json()['record']

    def data(self):
        return self.client.get(URL,params={'project_id':self.id}).json()

    def approve_release(self, note, headers=None):
        risk = next(v for v in self.data()['patrol']['projects'][0]['versions'] if v['id'] == self.v)
        return self.call('version_release', self.v, note=note, headers=headers, confirm_release=True,
                         evidence_token=risk['evidence_token'], exception_reason='历史演练未留存明细，上线前人工复查')

    def ready(self, ui=False):
        self.request = self.call('request_create',title='客户退款',customer='场馆',description='退票',expected='到账',priority=1)['id']
        self.v = self.call('version_create',title='V1.0',date='2027-04-28')['id']
        self.it = self.call('iteration_create',title='首轮',start='2027-04-01',end='2027-04-24',version_id=self.v,goal='可退票')['id']
        self.call('iteration_start',self.it)
        sr = self.call('story_create',request_id=self.request, title='原路退回',module='财务',ui=ui,
                       priority=1,description='退款',criteria='原路退回',iteration_id=self.it)
        self.s = sr['id']
        self.call('story_submit',self.s,prd='规则文档')
        self.call('story_review',self.s,passed=False,note='补边界')
        self.call('story_submit',self.s,prd='补充退款失败路径')
        self.call('story_review',self.s,passed=True,note='同意')
        self.call('story_design',self.s,design='幂等校验')
        self.call('story_tech',self.s,passed=True,note='通过')

    def task(self, kind, owner=None, status=200):
        return self.call('task_create',story_id=self.s,type=kind,title='退款',assignee=owner or self.me,
                         size='中',priority=2,start='2027-04-03',end='2027-04-19',estimate=4,status=status)

    def finish(self, task, qa=False, **kwargs):
        h = self.qa_headers if qa else None
        self.call('task_log',task,hours=2,remaining=0,note='进度',headers=h)
        return self.call('task_finish',task,result='通过',headers=h,**kwargs)


def test_delivery_complete_and_rework(client):
    p=Project(client,'cycle')
    p.ready(ui=True)
    dev=p.task('后端')['id']
    p.task('测试',p.me,status=422)
    test=p.task('测试',p.qa)['id']
    acceptance=p.data()['tasks'][-1]
    assert acceptance['type']=='产品验收' and acceptance['assignee']==p.me
    p.call('task_log',test,headers=p.qa_headers,hours=1,remaining=1,status=422)
    p.call('version_release',p.v,note='跳过验收',status=422)
    p.call('task_log',dev,headers=p.qa_headers,hours=1,remaining=1,status=403)
    p.finish(dev)
    design=p.task('UI')['id']
    p.finish(design)
    p.call('task_confirm',design,passed=False,note='缺文案')
    p.finish(design)
    p.call('task_confirm',design,passed=True,note='通过')
    assert p.data()['stories'][0]['status']=='测试可启动'
    p.finish(test,True)
    p.call('task_return',acceptance['id'],task_id=dev,note='核对退款金额')
    assert p.data()['stories'][0]['status']=='开发中'
    p.finish(dev)
    p.finish(test,True)
    p.finish(acceptance['id'])
    p.call('iteration_finish',p.it,note='复盘记录')
    p.approve_release('上线')
    data=p.data()
    assert data['requests'][0]['status']=='已发布'
    assert data['versions'][0]['branch']=='release/V1.0'
    assert data['stories'][0]['status']=='已发布'
    assert len(data['logs'])==7
    assert sum(x['spent'] for x in data['tasks'])==14
    p.call('version_release',p.v,note='重复',status=422)


def test_delivery_scope_and_history(client):
    p=Project(client,'scope')
    _,other=member('uninvited')
    assert client.get(URL,params={'project_id':p.id},headers=other).status_code==403
    p.call('version_create',headers=p.qa_headers,title='越权',status=403)
    p.call('request_create',headers=other,status=403)
    p.call('project_update',headers=p.qa_headers,status=403,**p.project)
    ticket=p.call('ticket_create',title='咨询',description='问题',customer='票房',expected='帮助',priority=2,assignee=p.qa)
    p.call('ticket_resolve',ticket['id'],headers=p.qa_headers,note='已解决')
    assert client.post(URL,json=dict(project_id=p.id,op='comment',revision=1,id=ticket['id'],note='过期')).status_code==409
    p.call('comment',ticket['id'],note='已确认')
    assert any(e['note']=='已确认' for e in p.data()['events'])
    x=Project(client,'scope2')
    x.call('comment',ticket['id'],note='跨项目',status=404)
    p.call('request_create',title='故障',priority=0,status=422)


def test_delivery_rework_preserves_team_and_inactive_people_can_leave(client):
    p=Project(client,'active')
    p.ready()
    dev=p.task('后端')['id']
    qa=p.task('测试',p.qa)['id']
    p.finish(dev)
    p.finish(qa,True)
    update=dict(p.project)
    update.update(roles={str(p.me):p.project['roles'][str(p.me)]},qa_map={})
    p.call('project_update',status=422,**update)
    p.finish(p.data()['tasks'][-1]['id'])
    p.call('project_update',**update)
    assert client.get(URL,params={'project_id':p.id},headers=p.qa_headers).status_code==403


def test_delivery_release_guards_and_iteration_promises(client):
    p=Project(client,'dates')
    p.ready()
    p.call('iteration_promise',p.it,headers=p.qa_headers,promised='2027-04-22',status=403)
    p.call('iteration_promise',p.it,promised='2027-04-31',status=422)
    row=p.call('iteration_promise',p.it,promised='2027-04-22',note='客户确认')
    assert row['promised']=='2027-04-22'
    p.call('iteration_finish',p.it,note='提前关闭',status=422)
    p.call('version_create',title='V1.0',date='2027-04-30',status=422)
    p.call('iteration_start',p.it,status=422)
    p.call('version_release',p.v,note='禁止提前发版',status=422)
