from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import pytest
from starlette.websockets import WebSocketDisconnect
from test_core import client, _fake_external


SOCKET = "/api/integrations/yuque/reader"
ORIGIN = {"origin":"http://10.15.9.200:8000", "host":"10.15.9.200:8000"}
URL = "https://www.yuque.com/gebiao/vemcnq/po4mggy5n47z4ilm"


@pytest.fixture
def agent(client, monkeypatch):
    from app.services import external_docs as ext
    from app.config import settings
    monkeypatch.setattr(ext, "_transport", _fake_external())
    for k,v in {"ZENTAO_BASE_URL":"https://lengliwh.chandao.net/", "ZENTAO_ACCOUNT":"qa",
                "ZENTAO_PASSWORD":"pwd", "YUQUE_TOKEN":"", "FIGMA_TOKEN":"bad"}.items():
        monkeypatch.setattr(settings,k,v)
    with ThreadPoolExecutor(2) as pool, client.websocket_connect(SOCKET, headers=ORIGIN) as ws:
        ws.send_json({"token":client.headers["Authorization"].split()[1]})
        channel = ws.receive_json()["reader"]
        def run(endpoint, body, **override):
            result = pool.submit(client.post,endpoint,json=body,headers={"X-KasiQA-Reader":channel})
            msg = pool.submit(ws.receive_json).result(timeout=4)
            assert msg["url"] == URL
            data = dict(id=msg["id"],path=urlparse(URL).path,title="图片上传改造",text="初始正文\n动态区块",
                        scan={"complete":True, "blocks":2, "cards":1, "images":0})
            ws.send_json(dict(data,**override))
            return result.result(timeout=5)
        yield run


def test_reject_foreign_origin_and_bad_login(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(SOCKET,headers={"origin":"https://other.invalid"}):
            pass
    with client.websocket_connect(SOCKET,headers=ORIGIN) as ws:
        ws.send_json({"token":"bad"})
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()


def test_agent_standalone_and_story(client, agent, monkeypatch):
    from app.services.zentao import ZentaoClient
    resp = agent('/api/documents/read',{"url":URL})
    assert resp.json()["preview"] == "初始正文\n动态区块"
    story = agent('/api/zentao/story',{"url":"4853"}).json()
    item = next(s for s in story["sources"] if s["source_type"]=="yuque")
    assert item["scan"]["cards"] == 1 and item["status"] == "ok"
    assert story["meta"]["prd_doc"] == URL
    assert client.get('/api/jobs/'+story['job_id']).json()['status']=='tasks'
    get_task = ZentaoClient.get_task
    def task(self, tid):
        data = get_task(self,tid)
        return dict(data,desc=URL)
    monkeypatch.setattr(ZentaoClient, "get_task",task)
    req = dict(base_url=story["base_url"],job_id=story["job_id"],story_id=4853,task_ids=[12340])
    tasks = agent('/api/zentao/tasks',req).json()
    design = next(s for s in tasks["sources"] if s["source_type"]=="yuque")
    assert design["kind"]=="design" and design["scan"]["complete"]
    assert tasks["meta"]["design_doc"]==URL


def test_fail_closed(client,agent):
    from app.services import yuque_agent
    assert not yuque_agent.connected("another-owner")
    for invalid in ({"path":"/another/doc/key"},{"scan":{"complete":False}}, {"text":""}):
        assert agent("/api/documents/read",{"url":URL},**invalid).status_code==422
    failed = agent("/api/zentao/story",{"url":"4853"},error="语雀文档加载不完整").json()
    assert next(s for s in failed["sources"] if s["source_type"]=="yuque")["status"]=="failed"
    assert client.post('/api/chat/stream',json={"job_id":failed["job_id"]}).status_code==409
    repaired=agent('/api/jobs/'+failed['job_id']+'/read-yuque',{}).json()
    assert repaired['sources'][1]['scan']['complete']


def test_upgrade_legacy_once(client,agent):
    story = client.post("/api/zentao/story",json={"url":"4853"},headers={"X-KasiQA-Reader":"unrelated"}).json()
    body = dict(job_id=story["job_id"],title="图片上传改造",url=URL,text="初始正文")
    old = client.post("/api/documents/from-chrome",json=body).json()["id"]
    path = "/api/jobs/"+story["job_id"]+"/read-yuque"
    rejected = agent(path,{},text="不同文档但字符更多").json()
    assert rejected["sources"][1].get("scan_error")
    assert old in rejected["attachment_ids"]
    upgraded = agent(path,{}).json()
    item = next(s for s in upgraded["sources"] if s["source_type"]=="yuque")
    assert item["previous_attachment_id"]==old and old not in upgraded["attachment_ids"]
    assert item["attachment_id"] in upgraded["attachment_ids"]
    assert client.post(path,json={}).json()["attachment_ids"] == upgraded["attachment_ids"]
    assert client.get('/api/jobs/'+story['job_id']).json()['status']=='tasks'



def test_chat_url_requires_story(client, agent):
    from test_jobs import story_fixture, turn
    assert client.post("/api/chat/stream", json={"message":"请分析 "+URL, "new_job": True}).status_code == 422
    jid = story_fixture()
    result = agent("/api/documents/read", {"job_id":jid, "url":URL})
    assert result.json()["job_id"] == jid
    _, cards = turn(client, job_id=jid)
    assert len(cards[0]["attachment_ids"]) == 2
    assert cards[0]["meta"]["prd_doc"] == URL


@pytest.mark.parametrize("origin", ["http://10.15.9.200:8000", "https://qa.internal.example"])
def test_lan_and_server_origin(client, origin):
    with client.websocket_connect(SOCKET, headers={"origin":origin,"host":urlparse(origin).netloc}) as ws:
        ws.send_json({"token":client.headers["Authorization"].split()[1]})
        assert ws.receive_json()["reader"]


def test_remote_download_never_reads_server_downloads(monkeypatch):
    from app.services import yuque_agent
    from app.services.external_docs import SourceError
    monkeypatch.setattr(yuque_agent, "_completed", lambda *a: pytest.fail("must not read server files"))
    monkeypatch.setattr(yuque_agent, "_exchange", lambda *a: {"error":"offline"})
    with pytest.raises(SourceError):
        yuque_agent.download("user",URL,{"name":"document.pdf","path":"/a/b/c","index":0,"size":"1 B"})

def test_browser_attachment_bytes_validated(monkeypatch):
    import base64
    from app.services import yuque_agent
    from app.services.external_docs import SourceError
    item={"name":"说明.txt","path":"/a/b/c","index":0,"size":"6 B","bytes":6}
    payload=dict(path=item['path'],name=item['name'],size=item['size'],data=base64.b64encode('说明'.encode()).decode())
    monkeypatch.setattr(yuque_agent,'_exchange',lambda *args:payload)
    assert yuque_agent.download('owner',URL,item)=='说明'.encode()
    payload['name']='其他.txt'
    with pytest.raises(SourceError):yuque_agent.download('owner',URL,item)

@pytest.mark.parametrize("invalid", [False, True])
def test_remote_chunked_attachment(client, agent, invalid, monkeypatch):
    monkeypatch.setattr("app.services.review_files.YUQUE_AUTO_DOWNLOAD", True)  # legacy transport
    import base64
    from concurrent.futures import ThreadPoolExecutor
    from app.db import SessionLocal
    from app.models import Attachment
    file={"name":"说明.txt","size":"6 B"}
    row=agent('/api/zentao/story',{"url":"4853"},text="",files=[file]).json()
    key=row['sources'][1]['files'][0]['key']
    with ThreadPoolExecutor(1) as pool, client.websocket_connect(SOCKET,headers=ORIGIN) as ws:
        ws.send_json({"token":client.headers['Authorization'].split()[1]})
        channel=ws.receive_json()['reader']
        future=pool.submit(client.post,f"/api/jobs/{row['job_id']}/review-files",
            json={"pending":[key],"selected":[key]},headers={"X-KasiQA-Reader":channel})
        req=ws.receive_json()
        ws.send_json({"id":req['id'],"type":"file_chunk","seq":0,
            "data":base64.b64encode('说明'.encode()).decode()})
        assert ws.receive_json()=={"ack":req['id'],"seq":0}
        ws.send_json(dict(id=req['id'],type='file_complete',chunks=2 if invalid else 1,
            path=req['file']['path'],name=file['name'],size=file['size']))
        result=future.result(timeout=5).json()['sources'][1]['files'][0]
        assert result['status']==('failed' if invalid else 'ok')
        if not invalid:
            with SessionLocal() as db:assert db.get(Attachment,result['attachment_id']).extracted_text=='说明'
