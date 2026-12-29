"""Only observed call metadata is available through the personal drawer or job stream."""
from types import SimpleNamespace as NS
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from test_core import client
from app.main import app
from app.ai_platform import activity, gateway, model_settings
from app.db import SessionLocal
from app.models import Run, User
from app.services.auth import create_token

URL = '/api/platform/my-activity'


def member(name):
    with SessionLocal() as db:
        u = User(username=name, role='member', password_hash='unused')
        db.add(u)
        db.commit()
        return {'Authorization': 'Bearer ' + create_token(u)}


def test_call_lifecycle_privacy_and_failure(client):
    with TestClient(app) as anonymous:
        assert anonymous.get(URL).status_code == 401
    auth = member('activity-reader')
    def read():
        result = client.get(URL, headers=auth)
        assert result.status_code == 200
        assert 'no-store' in result.headers['Cache-Control']
        assert 'NEVER' not in result.text
        return result.json()

    streamed = []
    with gateway.track('activity-reader', 'NEVER-trace'), activity.listen(streamed.append):
        with gateway.meter('local','qwen3:8b','kasiqa.coverage','NEVER-prompt',
                           ['NEVER-document'], {'messages':['NEVER-query']}) as result:
            item = read()['running'][0]
            assert item['label'] == '测试点提取' and item['route'] == '本地'
            assert item['status'] == 'running'
            assert not client.get(URL+'?actor=activity-reader').json()['running']
            result.append(NS(usage=NS(prompt_tokens=15,completion_tokens=9),
                             choices=[NS(message=NS(content='NEVER-result',reasoning_content='NEVER'))]))
        assert not read()['running']
        assert read()['finishing'][0]['id']==item['id']
        with pytest.raises(ValueError):
            with gateway.meter('cloud','https://NEVER?token=a','product.answer','prod'):
                raise ValueError('NEVER-message')
    assert 'NEVER' not in str(streamed)
    assert [r['status'] for r in streamed]==['running','ok','running','error']
    assert streamed[0]['id']==streamed[1]['id']==item['id']
    assert streamed[1]['input_tokens']==15 and streamed[1]['output_tokens']==9
    rows = read()['items']
    assert len(rows)==2 and rows[1]['references']==1
    assert rows[0]['status']=='error' and rows[0]['output_tokens'] is None
    assert client.get(URL+'?failed=true',headers=auth).json()['items']==rows[:1]
    assert item['id'] not in client.get(URL).text
    assert client.get(URL+'?before='+item['id']).status_code==404


@pytest.mark.parametrize('db_clock', [True, False])
def test_activity_page_same_timestamp_and_scope(client, db_clock):
    name = 'activity-paging-' + str(db_clock)
    auth = member(name)
    when = None if db_clock else datetime.now(timezone.utc)
    with SessionLocal() as db:
        for i in range(58):
            db.add(Run(actor=name,agent='platform',task='embedding',trace='NEVER',
                       model='bge-m3',prompt='embedding.v1',status='ok',elapsed_ms=3,provider='cloud',
                       created_at=when, citations=[]))
        db.commit()
    first=client.get(URL,headers=auth).json()
    second=client.get(URL+'?before='+first['next'],headers=auth).json()
    assert len(first['items'])==50 and len(second['items'])==8 and not second['next']
    assert len({i['id'] for i in first['items']+second['items']})==58
    assert first['items'][0]['label']=='向量化' and 'NEVER' not in str(first)


def test_listener_does_not_interfere_or_duplicate_billing(client):
    actor='activity-listener'
    auth=member(actor)
    def broken(_):
        raise RuntimeError("observer")
    events=[]
    with gateway.track(actor) as rows, activity.listen(events.append):
        with activity.listen(broken), gateway.meter('local','model','product.review','product.review.precheck.v1-abc'):
            pass
        with gateway.meter('cloud','model','workspace.intent','prompt'):
            pass
    assert len(rows)==2 and len(events)==2
    assert len(client.get(URL,headers=auth).json()['items'])==2
    assert all(activity.label(k) == v for k,v in model_settings.SCENES.items())
    assert activity.label('inactive.unregistered') == '模型调用'


def test_process_receipt_binds_current_request_only(client, monkeypatch):
    import json
    import base64
    auth = member('activity-intent')
    monkeypatch.setattr(model_settings, 'snapshot', lambda: model_settings.State(
        mode='local', choices={'local': {'workspace.intent': 'local:qwen3:8b'}}))
    monkeypatch.setattr(gateway.ollama,'complete',lambda **kw:NS(
        choices=[NS(message=NS(content='{"intent":"bugs"}',reasoning_content='NEVER'))],
        usage=NS(prompt_tokens=13,completion_tokens=7)))
    r=client.post('/api/home/assistant',headers=auth,json={'question':'帮我看看 NEVER','use_model':True})
    assert r.is_success
    payload=base64.b64decode(r.headers['X-AI-Activity'])
    assert b'NEVER' not in payload
    receipt=json.loads(payload)
    assert receipt['total']==1 and receipt['events'][0]['label']=='首页意图识别'
    assert receipt['events'][0]['output_tokens']==7
    assert receipt['events'][0]['model']=='qwen3:8b'
    assert 'X-AI-Activity' not in client.get(URL,headers=auth).headers
    assert 'X-AI-Activity' not in client.post('/api/home/assistant',headers=auth,json={'question':'我的 Bug'}).headers


def test_default_request_window_and_foreign_nested_scope(client, monkeypatch):
    import base64
    import json
    from app.services import workspace_assistant
    auth = member('activity-http')
    other = member('activity-nested')

    def simulate_request(db, user, body):
        for i in range(8):
            with gateway.meter('local', 'contact@example.com', 'kasiqa.coverage', 'qa') as result:
                result.append(NS(usage=NS(prompt_tokens=i, completion_tokens=None)))
        with gateway.track('activity-nested'):
            with gateway.meter('cloud', 'model', 'product.answer', 'qa'):
                pass
        return {'answer': 'done'}

    monkeypatch.setattr(workspace_assistant, 'respond', simulate_request)
    r = client.post('/api/home/assistant', headers=auth, json={'question':'test'})
    summary = json.loads(base64.b64decode(r.headers['X-AI-Activity']))
    assert summary['total'] == 8
    assert [e['input_tokens'] for e in summary['events']] == list(range(2, 8))
    rows = client.get(URL, headers=auth).json()['items']
    assert len(rows) == 8 and all(r['model']=='未提供' for r in rows)
    assert len(client.get(URL, headers=other).json()['items']) == 1


def test_background_index_inherits_only_the_actor(client, monkeypatch):
    import threading
    from app.services import cases
    auth = member('activity-worker')
    completed = threading.Event()

    def embed(ids):
        with gateway.meter('local', 'bge-m3', 'platform.embedding', 'embedding.v1'):
            pass
        completed.set()

    threads = []
    real_thread = threading.Thread
    def remember(**kw):
        threads.append(real_thread(**kw))
        return threads[-1]
    monkeypatch.setattr(cases, 'embed_cases', embed)
    with gateway.track('activity-worker') as parent, monkeypatch.context() as m:
        m.setattr(cases.threading, 'Thread', remember)
        cases._background_embeddings([1])
        assert completed.wait(3)
        threads[0].join(timeout=3)
    assert not parent
    assert [r['label'] for r in client.get(URL, headers=auth).json()['items']] == ['向量化']
