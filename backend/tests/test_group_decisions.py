"""Only user-confirmed subsets in one evidenced scope, never a batch import."""
from copy import deepcopy
from test_core import client
from test_refinement_api import seed
from app.db import SessionLocal
from app.models import GenerationJob, Operation, DraftReceipt


def groups_task(**options):
    items = [dict(id=f'T{i}', rule_id=f'R{i}', point=f'{vendor}同车牌多账号同时唤起支付，确认限制 {i}',
                  action='待确认', unclear=True, selected=False, case_ids=[], evidence_ids=[])
             for i, vendor in enumerate(['博思高'] * 3 + ['飞进'] * 2 + ['深富士'] * 2)]
    items[6]['exclusion'] = '不在范围'
    items.append(dict(items[0], id='T7', source='飞进说明'))
    items.append(dict(items[0], id='T8', clarification='已确认'))
    items.append(dict(items[0], id='T9', selected=True, confirm_new=True, action='新增'))
    url, card = seed(items=items, pending_ids=['T0','T1','T2','T3','T4'], **options)
    return url.removesuffix('refine')+'decisions', card


def test_group_atomic_subset_retry_and_audit(client):
    url, card = groups_task()
    response = client.get(url)
    assert response.status_code == 200
    result = response.json()
    assert result['revision'] == 3
    bundles = {g['scope']:g for g in result['groups']}
    assert set(bundles) == {'博思高','飞进'}
    assert bundles['博思高']['ids'] == ['T0','T1','T2']
    body = dict(revision=3, key=bundles['博思高']['key'], ids=['T0','T1'], answer='同车牌只允许单账号发起，见确认单 A9')
    for ids in [['T0','T3'], ['T3'], ['T0','T0'], ['T1','T7'],['T8'],['T9']]:
        assert client.post(url, json=dict(body, ids=ids)).status_code in (409,422)
    assert client.post(url, json=dict(body, answer=' ')).status_code==422
    response = client.post(url,json=body)
    assert response.status_code==200, response.text
    assert response.json()['revision']==4
    assert client.post(url,json=body).status_code==409
    with SessionLocal() as db:
        job=db.get(GenerationJob, card['job_id'])
        updated=job.state['messages'][-1]['cards'][0]
        assert updated['pending_ids']==['T2','T3','T4']
        assert all(p['clarification']==body['answer'] and p['action']=='新增' and p['selected'] for p in updated['items'][:2])
        assert updated['items'][2:]==card['items'][2:]
        assert job.status=='coverage' and not db.query(DraftReceipt).filter_by(job_id=job.id).count()
        assert db.query(Operation).filter_by(target=job.id,action='归并澄清').count()==1
        assert updated['group_history'][0]['ids']==body['ids']


def test_no_partial_or_historical_decision(client):
    for changes in ({'cursor':1}, {'_submitted': True}, {'analysis':{'status':'running'}}):
        url, _ = groups_task(**changes)
        assert client.get(url).status_code==409


def test_images_and_separate_environments_need_separate_confirmation(client):
    rows=[dict(id=f'T{i}', point=f'{env} 退票手续费如何核对', action='待确认', unclear=True, selected=False,
               source=source, case_ids=[], evidence_ids=[]) for i, (env,source) in enumerate([
        ('UAT','规则'), ('生产环境','规则'), ('','Figma《收银台》'), ('','Figma《收银台》'),
        ('','规则 · 博思高'), ('','规则 · 飞进')])]
    path, _=seed(items=rows)
    assert client.get(path.replace('/refine','/decisions')).json()['groups']==[]


def test_missing_material_and_implicit_environment_are_not_common_business_rules(client):
    rows = [dict(id=f'T{i}', point=f'{env}退款手续费如何确认', action='待确认', unclear=True,
                 selected=False, source='同一份需求', dimension=dim, case_ids=[], evidence_ids=[])
            for i, (env, dim) in enumerate([('在Prod', '计费'), ('', '计费'),
                                           ('', '资料缺失'), ('', '范围确认')])]
    path, _ = seed(items=rows)
    assert client.get(path.replace('/refine', '/decisions')).json()['groups'] == []
