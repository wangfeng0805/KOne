from test_core import client


def test_field_search(client, monkeypatch):
    from app.services import llm
    monkeypatch.setattr(llm, "embedding_enabled", lambda: False)
    monkeypatch.setattr(llm, "embed_info", lambda: {})
    def search(**args):
        r = client.post('/api/search', json=args)
        assert r.status_code == 200, r.text
        return [x['id'] for x in r.json()['items']]
    base = dict(title='商品%_a', priority=1, requirement_ids='REQ-12, REQ-123',
                steps=[dict(step='提交退款', expected='成功'), dict(step='确认', expected='到账')])
    cid = client.post('/api/cases', json=base).json()['id']
    client.post('/api/cases', json=dict(base, title='商品xa', steps=[dict(step='成功',expected='退款失败')]))
    rules = [dict(field='title', op='contains', value='商品'), dict(field='step', op='contains', value='退款'),
             dict(field='expected', op='not_contains', value='失败'),dict(field='priority',op='eq',value='1'),
             dict(field='requirement_ids', op='eq', value='req-12')]
    assert search(mode='advanced', rules=rules) == [cid]
    assert search(mode='advanced', rules=[dict(field='expected', op='eq',value='到账')]) == [cid]
    assert search(mode='advanced', rules=[dict(field='requirement_ids', op='eq',value='REQ-1')]) == []
    assert search(mode='exact', query='商品 %_A 到账') == [cid]
    assert search(mode='exact', query=f'#{cid}') == [cid]
    assert client.post('/api/search',json=dict(mode='advanced',rules=[])).status_code == 422
    assert client.put(f'/api/cases/{cid}',json=dict(base,title='变更标题')).is_success
    assert search(mode='advanced', rules=rules) == []
    assert search(mode='exact',query='变更标题') == [cid]
