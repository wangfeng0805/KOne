"""Product-first version planning, with the existing project role boundary."""
from test_core import client
from test_delivery import URL


def test_first_version_and_team_are_atomic_and_scoped(client):
    me = client.get(URL).json()['me']
    pm, product_headers = account(client, 'PM')
    dev, dev_headers = account(client, 'DEV')
    def post(headers=None, status=200, **fields):
        res = client.post(URL, json=fields, headers=headers or {})
        assert res.status_code == status, res.text
        return res.json()
    data = client.get(URL).json()
    product = '停车管理'
    assert product in data['product_groups']['标准产品']
    args = dict(op='product_version_create', product=product, title='V1.0', date='2027-02-01',
                pm=pm, lead=dev, goal='产品升级')
    post(product_headers,403,**args)
    for invalid in [dict(product='随便填'),dict(title='V/1'),dict(date='无效日期'),dict(lead=98765000)]:
        post(status=422,**{**args,**invalid})
        assert not any(p['product']==product for p in client.get(URL).json()['projects'])
    created = post(**args, roles={str(pm):['项目管理员']},release=dev)
    pid = created['project_id']
    assert created['record']['title']=='V1.0'
    post(status=409,**args)
    def data_as(headers):
        return client.get(URL,params={'project_id':pid},headers=headers).json()
    first = data_as(product_headers)
    assert first['project']['title']=='日常研发' and first['project']['product']==product
    assert first['project']['roles']=={str(me):['项目管理员','发版'],str(pm):['产品'],str(dev):['研发负责人']}
    assert first['versions'][0]['assignee']==me
    assert first['projects'][0]['can_version'] and not data_as(dev_headers)['projects'][0]['can_version']
    assert not first['product_groups'] and not first['can_qa'] and not data_as(dev_headers)['can_qa']
    update = dict(op='version_create',project_id=pid,revision=first['project']['revision'], title='V2.0', date='2027-03-01')
    post(dev_headers,403,**update)
    post(product_headers,**update)
    post(product_headers,409,**update)
    final = data_as(product_headers)
    assert len(final['projects'])==1 and [v['title'] for v in final['versions']]==['V1.0','V2.0']
    assert final['project']['roles']==first['project']['roles']
    assert [e['op'] for e in final['events']]==['version_create','version_create']


def test_first_version_one_person_can_hold_multiple_roles(client):
    uid = client.get(URL).json()['me']
    product='场地预订系统'
    result=client.post(URL,json=dict(op='product_version_create',product=product,title='1.0',date='2027-04-16',
                                     pm=uid,lead=uid))
    assert result.status_code==200, result.text
    project=client.get(URL,params=dict(project_id=result.json()['project_id'])).json()['project']
    assert set(project['roles'][str(uid)])=={'产品','研发负责人','发版','项目管理员'}


def test_pair_setup_is_explicit_scoped_and_requires_two_different_people(client):
    pm, headers = account(client, 'PM', 'pair_')
    dev, _ = account(client, 'DEV', 'pair_')
    admin = client.get(URL).json()['me']
    fields = dict(op='product_version_create', product='订单管理', title='V1', date='2027-01-01',
                  pm=pm, lead=dev, pair_lane='前端B')
    assert client.post(URL, json=fields, headers=headers).status_code == 403
    for invalid in [dict(lead=pm), dict(pair_lane='项目管理员'), dict(pair_lane=['后端'])]:
        assert client.post(URL, json={**fields, **invalid}).status_code == 422
    result = client.post(URL, json=fields)
    assert result.status_code == 200, result.text
    data = client.get(URL, params={'project_id':result.json()['project_id']}, headers=headers).json()
    p = data['project']
    assert p['roles'] == {str(admin):['项目管理员'], str(pm):['产品','测试','发版'],
                          str(dev):['研发负责人','前端B']}
    assert p['qa_map'] == {'通用':pm}
    assert p['release'] == data['versions'][0]['assignee'] == pm
    assert not data['can_qa'] and not data['admin']


def account(client, job, prefix='rd_start_'):
    data = dict(username=prefix + job.lower(), display_name='示例' + job, password='isolated_fixture_321',
                role='member', jobs=[job])
    res = client.post('/api/users',json=data)
    assert res.status_code == 200
    auth = client.post('/api/auth/login', json={k:data[k] for k in ['username','password']}).json()
    assert auth['user']['jobs']==[job]
    return auth['user']['id'], {'Authorization':'Bearer '+auth['token']}
