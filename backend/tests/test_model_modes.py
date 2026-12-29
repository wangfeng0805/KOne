from types import SimpleNamespace as NS
import json

import pytest

from app.ai_platform import gateway
from app.ai_platform.model_mode import current_mode, use_mode
from app.config import settings
from app.services import llm, ollama
from test_core import client


@pytest.fixture
def routes(monkeypatch):
    calls = []
    monkeypatch.setattr(settings, "LOCAL_CHAT_MODEL", "qwen3.8:27b-q4_K_M")
    monkeypatch.setattr(settings, 'AI_TASK_MODELS_JSON', '{"kasiqa.chat":"fixture-cloud"}')

    def local(payload):
        calls.append(('local', payload))
        return {"message": {"content": '{"points":[]}'}, "prompt_eval_count": 36, "eval_count": 9}

    def cloud(**kwargs):
        calls.append(('cloud', kwargs))
        return NS(choices=[NS(message=NS(content="remote"))])

    monkeypatch.setattr(ollama, "_send", local)
    return calls, NS(chat=NS(completions=NS(create=cloud)))


def test_hybrid_and_switching(routes):
    calls, cloud = routes
    assert current_mode() == "hybrid"
    for key in ('kasiqa.coverage','product.answer','kasiqa.vision','kasiqa.chat','kasiqa.resolve','kasiqa.review'):
        gateway.complete(cloud, key, messages=[])
    assert [i[0] for i in calls] == ['local']*3+['cloud']*3
    assert calls[3][1]['model'] == 'fixture-cloud'
    with use_mode('local'):
        gateway.complete(cloud,'kasiqa.chat',messages=[])
        assert calls[-1][1]['model']==settings.LOCAL_CHAT_MODEL
        assert calls[-1][1]['think'] is False
    with use_mode('cloud'):
        gateway.complete(cloud,'kasiqa.coverage',messages=[])
        assert calls[-1][0]=='cloud'
    assert current_mode() == 'hybrid'


def test_no_egress_on_error_or_oversize_and_local_metering(client,routes,monkeypatch):
    calls, cloud = routes
    with use_mode('local'), gateway.track('admin') as records:
        gateway.complete(cloud,'kasiqa.coverage',messages=[],response_format={'type':'json_object'})
        assert calls[-1][1]['format']=='json'
        assert records[0].cost==0 and records[0].input_tokens==36
        assert records[0].model==settings.LOCAL_CHAT_MODEL
        monkeypatch.setattr(ollama,'_send',lambda pkt: (_ for _ in ()).throw(TimeoutError('private')))
        with pytest.raises(RuntimeError,match='本地'):
            gateway.complete(cloud,'kasiqa.chat',messages=[])
        with pytest.raises(RuntimeError,match='本地'):
            gateway.complete(cloud,'kasiqa.chat',messages=[dict(role='user',content='长'*50000)])
        assert len(calls)==1
    with gateway.track('admin') as records:
        gateway.complete(cloud,'kasiqa.coverage',messages=[])
        assert [r.status for r in records]==['error','ok']
    assert calls[-1][0]=='cloud'


def test_local_tool_roundtrip_and_images(routes,monkeypatch,tmp_path):
    calls, cloud = routes
    def local(payload):
        calls.append(('local',payload))
        return {'message':{'content':'','tool_calls':[{'function':{'name':'search','arguments':{'q':'退款'}}}]}}
    original = ollama._send
    monkeypatch.setattr(ollama,'_send',local)
    with use_mode('local'):
        assert llm.chat_client() is not None
        result = gateway.complete(cloud,'kasiqa.chat',messages=[],tools=[{'type':'function'}])
        call=result.choices[0].message.tool_calls[0]
        assert json.loads(call.function.arguments)=={'q':'退款'}
        monkeypatch.setattr(ollama,'_send',original)
        gateway.complete(cloud,'kasiqa.chat',messages=[
            dict(role='assistant',content='',tool_calls=[dict(id=call.id,type='function',function=dict(name='search',arguments=call.function.arguments))]),
            dict(role='tool',tool_call_id=call.id,content='ok')])
        assert calls[-1][1]['messages'][-1]['tool_name']=='search'
        photo=tmp_path/'pic.png'
        photo.write_bytes(b'pic')
        assert llm.caption_image(str(photo),'image/png')
        assert calls[-1][1]['messages'][0]['images']==['cGlj']


def test_status_and_mode_validation(client, routes, monkeypatch):
    monkeypatch.setattr(ollama,'available',lambda: True)
    path='/api/platform/model-modes'
    d=client.get(path).json()
    assert d['local_available'] and d['local_model']==settings.LOCAL_CHAT_MODEL and d['mode']=='hybrid'
    assert client.get(path,headers={'X-AI-Mode':'local'}).json()['mode']=='local'
    assert client.get(path,headers={'X-AI-Mode':'notlocal'}).status_code==400
    assert client.get(path,headers={'X-AI-Mode':'cloud'}).json()['mode']=='cloud'
    assert client.get(path,headers={'Authorization':'Bearer invalid'}).status_code==401


def test_member_cannot_inspect_or_override_mode(client, monkeypatch):
    monkeypatch.setattr(ollama, "available", lambda: True)
    credentials = dict(username="mode-member", password="fixture-password")
    assert client.post("/api/users", json=dict(credentials, jobs=["QA"])).status_code == 200
    token = client.post("/api/auth/login", json=credentials).json()["token"]
    headers = {"Authorization": "Bearer " + token}
    assert client.get("/api/platform/model-modes", headers=headers).status_code == 403
    assert client.get("/api/auth/me", headers=headers).status_code == 200
    assert client.get("/api/guide", headers={**headers, "X-AI-Mode": "hybrid"}).status_code == 200
    for mode in ("cloud", "local", "chatgpt"):
        r = client.post("/api/guide/ask", data={"question": "什么是测试点"},
                        headers={**headers, "X-AI-Mode": mode})
        assert r.status_code == 403
