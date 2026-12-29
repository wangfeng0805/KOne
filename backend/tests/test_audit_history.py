from test_core import client


def test_revision_and_audit(client, monkeypatch):
    from app.services import llm
    monkeypatch.setattr(llm, 'embedding_enabled', lambda: False)
    original = dict(title="历史对比用例", product="版本测试", priority=4, version="v2",
                    steps=[dict(step="检查", expected="成功")])
    cid = client.post('/api/cases', json=original).json()['id']
    url = f'/api/cases/{cid}'
    assert client.post('/api/cases/batch', json=dict(ids=[cid],priority=1)).is_success
    restore = dict(revision=1, expected_revision=2)
    assert client.post(url+'/restore',json=restore).json()['revision'] == 3
    assert client.post(url+'/restore',json=restore).status_code == 409
    assert client.put(url,json=dict(original,expected_revision=1)).status_code == 409
    assert client.post(url+'/restore',json=dict(revision=999,expected_revision=3)).status_code == 404
    rows = client.get(url+'/history').json()
    assert [r['snapshot']['priority'] for r in rows] == [4,1,4]
    assert rows[0]['snapshot'] == rows[-1]['snapshot']
    assert client.post(url+'/restore',json=dict(revision=2,expected_revision=3)).is_success
    assert client.get(url).json()['priority'] == 1
    logs = client.get('/api/operations',params={'q':original['title']}).json()['items']
    assert [r['action'] for r in logs][:4] == ['回退用例','回退用例','批量修改','创建用例']
    assert all(r['actor']=='admin' for r in logs)


def test_log_scope_and_sensitive_values(client):
    account = dict(username='auditscope', password='fixture-only-secret')
    assert client.post('/api/users', json=dict(account, jobs=['QA'])).is_success
    logs = client.get('/api/operations',params={'q':account['username']})
    assert logs.json()['total'] == 1 and account['password'] not in logs.text
    token = client.post('/api/auth/login', json=account).json()['token']
    own = client.get('/api/operations',headers={'Authorization':'Bearer '+token})
    assert own.json()['items'] == []


def test_batch_undo(client, monkeypatch):
    from app.services import llm
    monkeypatch.setattr(llm, 'embedding_enabled', lambda: False)
    ids = [client.post('/api/cases',json=dict(title=f'批次样本{p}', priority=p)).json()['id'] for p in (1,2,4)]
    def batch(p):
        return client.post('/api/cases/batch',json=dict(ids=ids,priority=p)).json()['operation_id']
    def undo(op):
        return client.post(f'/api/operations/{op}/undo')
    op = batch(4)
    assert client.put(f'/api/cases/{ids[0]}',json=dict(title='保留新标题',priority=4)).is_success
    assert undo(op).json()['updated'] == 2
    assert undo(op).status_code == 409
    def read():
        return [client.get(f'/api/cases/{i}').json() for i in ids]
    rows = read()
    assert [r['priority'] for r in rows] == [1,2,4]
    assert rows[0]['title']=='保留新标题' and rows[2]['revision']==1
    op = batch(3)
    client.post('/api/cases/batch',json=dict(ids=[ids[-1]],priority=2))
    assert undo(op).status_code == 409
    assert [r['priority'] for r in read()] == [3,3,2]
    assert client.post('/api/users',json=dict(username='otherbatch',password='otherfixture',jobs=['QA'])).is_success
    token = client.post('/api/auth/login',json=dict(username='otherbatch',password='otherfixture')).json()['token']
    assert client.post(f'/api/operations/{op}/undo',headers={'Authorization':'Bearer '+token}).status_code == 404


def test_partial_reversible_undo(client, monkeypatch):
    from app.services import llm
    monkeypatch.setattr(llm, 'embedding_enabled', lambda: False)
    ids = [client.post('/api/cases',json=dict(title=f'冲突测试{n}',priority=1)).json()['id'] for n in range(20)]
    op = client.post('/api/cases/batch',json=dict(ids=ids,priority=4)).json()['operation_id']
    client.post('/api/cases/batch',json=dict(ids=ids[:1],priority=3))
    def preview(i):
        return client.get(f'/api/operations/{i}/changes').json()
    def undo(i,subset):
        return client.post(f'/api/operations/{i}/undo',json={'ids':subset})
    assert sum(r['state']=='conflict' for r in preview(op)) == 1
    assert undo(op,ids).status_code == 409
    result = undo(op,ids[1:]).json()
    assert result['updated']==19
    inverse = result['operation_id']
    assert client.get(f'/api/cases/{ids[0]}').json()['priority']==3
    assert undo(inverse,ids[1:2]).is_success
    assert [r['state'] for r in preview(op)][:3]==['conflict','ready','undone']
    assert undo(op,ids[1:2]).is_success
    assert undo(inverse,ids[1:2]).status_code==409
    assert undo(inverse,ids[2:]).is_success
    assert sum(r['state']=='ready' for r in preview(op))==18
