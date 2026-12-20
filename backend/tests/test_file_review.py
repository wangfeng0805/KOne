"""Attachment-only Yuque cards, duplicate links and explicit decisions."""
import copy
import pytest
from test_core import client, _fake_external
from test_yuque_agent import agent, URL
from app.services import zentao, external_docs as ext
from app.db import SessionLocal
from app.models import Attachment, GenerationJob

FILES = [dict(name="平台说明.txt", size="6 B"),dict(name="停车.pdf",size="41.6 MB")]
MOVED = "/gebiao/aywalu/po4mggy5n47z4ilm"


def test_select_only_and_block_until_review(client,agent,monkeypatch):
    monkeypatch.setattr("app.services.review_files.YUQUE_AUTO_DOWNLOAD", True)  # legacy transport
    row = agent('/api/zentao/story',{"url":"4853"}, path=MOVED, text="", files=FILES).json()
    source = row["sources"][1]
    assert source["status"] == "ok" and not source["attachment_id"]
    assert source["files"][1]["size"]=="41.6 MB"
    assert len(row["attachment_ids"]) == 1
    job = row["job_id"]
    url = f"/api/jobs/{job}/review-files"
    assert client.post('/api/chat/stream',json={"job_id":job}).status_code == 409
    keys = [f["key"] for f in source["files"]]
    assert client.post(url,json={"pending":keys,"selected":["other"]}).status_code==409
    assert client.post(url,json={"pending":[],"selected":[],"skip_rest":True}).status_code==409
    from app.services import yuque_agent
    calls=[]
    def download(owner, url, file):
        calls.append(file["name"])
        return "说明".encode()
    monkeypatch.setattr(yuque_agent, "download",download)
    reply=client.post(url,json={"pending":keys,"selected":keys[:1],"skip_rest":True})
    assert reply.status_code==200,reply.text
    updated=reply.json()
    files=updated["sources"][1]["files"]
    assert [f["status"] for f in files]==["ok","skipped"]
    assert calls==["平台说明.txt"]
    assert len(updated["attachment_ids"]) == 2
    with SessionLocal() as db:
        att=db.get(Attachment,updated["attachment_ids"][-1])
        assert att.extracted_text=="说明" and att.kind=="prd"
    assert client.post(url,json={"pending":keys,"selected":keys}).status_code==409
    assert client.get("/api/jobs/"+job).json()["messages"][0]["cards"][0]["sources"][1]["files"]==files
    assert client.post('/api/chat/stream',json={"job_id":job}).status_code==200


def test_no_cross_team_redirect(client,agent):
    for path in ("/other/aywalu/po4mggy5n47z4ilm","/gebiao/aywalu/other"):
        assert agent("/api/documents/read",{"url":URL},path=path,files=FILES).status_code==422


def test_shared_tasks_and_repair_existing(client,agent,monkeypatch):
    monkeypatch.setattr("app.services.review_files.YUQUE_AUTO_DOWNLOAD", True)  # legacy transport
    row=agent('/api/zentao/story',{"url":"4853"}).json()
    monkeypatch.setattr(zentao.ZentaoClient,"get_task",lambda self,tid:dict(id=tid,desc=URL,name="测试"))
    req=dict(job_id=row["job_id"],base_url=row["base_url"],story_id=4853,task_ids=[12340,12268])
    tasks=agent("/api/zentao/tasks",req,error="跳转").json()
    assert len(tasks["sources"])==3
    with SessionLocal() as db:
        from app.services import jobs
        j=db.get(GenerationJob,row["job_id"])
        sources=jobs.card_of(j,"zentao_story")["taskSources"]
        sources.append(copy.deepcopy(sources[1]))
        jobs.save(j)
        db.commit()
    url="/api/jobs/"+row["job_id"]
    saved=agent(url+"/read-yuque",{},path=MOVED,files=FILES,text="").json()
    assert len(saved["taskSources"])==3
    doc=saved["taskSources"][1]
    assert doc["chars"]==0 and doc["status"]=="ok"
    keys=[f["key"] for f in doc["files"]]
    from app.services import yuque_agent
    def fail(*a): raise ext.SourceError("链接过期")
    monkeypatch.setattr(yuque_agent,"download",fail)
    r=client.post(url+"/review-files",json={"pending":keys,"selected":keys[:1],"skip_rest":True}).json()
    assert r["taskSources"][1]["files"][0]["status"]=="failed"
    assert client.post('/api/chat/stream',json={"job_id":row["job_id"]}).status_code==409
    r=client.post(url+"/review-files",json={"pending":keys[:1],"selected":[],"skip_rest":True}).json()
    assert r["taskSources"][1]["files"][0]["status"]=="skipped"
    assert r["attachment_ids"]==saved["attachment_ids"]


def test_zentao_no_automatic_get(client,agent,monkeypatch):
    z=zentao.ZentaoClient
    def story(self, *a):
        return self._story_out(dict(id=1225,title="测试",files=[dict(id=4439,title="说明.txt",size="6"),
            dict(id=1,title="超大.pdf",size=90_000_000)],spec='<a href="file-read-4439.html">Word</a><img src="file-read-4439.html">'),"","",[])
    monkeypatch.setattr(z,"get_story",story)
    calls=[]
    def get(self,fid,**kw):
        calls.append(fid)
        return "演示".encode()
    monkeypatch.setattr(z,"download_file",get)
    row=client.post('/api/zentao/story',json={"url":"1225"}).json()
    assert calls==[]
    keys=[f["key"] for f in row["sources"][0]["files"]]
    url=f'/api/jobs/{row["job_id"]}/review-files'
    assert client.post(url,json={"pending":keys,"selected":keys[1:]}).status_code==422
    assert calls==[]
    card=client.post(url,json={"pending":keys,"selected":keys[:1],"skip_rest":True}).json()
    assert calls==[4439] and len(card["attachment_ids"])==2
    assert card["sources"][0]["files"][0]["chars"]==2


def test_legacy_doc(tmp_path):
    import subprocess, shutil
    if not shutil.which("textutil"): pytest.skip("macOS")
    from app.services.doc_parser import parse_file
    p=tmp_path/"demo.doc"
    subprocess.run(["textutil","-convert","doc","-format","txt","-stdin","-output",str(p)],
                   input="停车说明".encode(),check=True)
    assert "停车说明" in parse_file(str(p),p.name,"")[1]



def test_supplement_review_requires_story(client,agent):
    from test_jobs import story_fixture
    assert agent('/api/documents/read',{"url":URL},text="",files=FILES).status_code == 422
    jid=story_fixture()
    card=agent("/api/documents/read",{"job_id":jid,"url":URL},text="费用说明",files=FILES).json()["review"]
    assert card["type"]=="zentao_story"
    assert len(card["attachment_ids"])==2
    assert client.post("/api/chat/stream",json={"job_id":jid}).status_code==409
    keys=[f["key"] for f in card["sources"][-1]["files"]]
    review="/api/jobs/"+jid+"/review-files"
    assert client.post(review,json={"pending":keys,"selected":[]}).status_code==422
    assert client.post(review,json={"pending":keys,"selected":[],"skip_rest":True}).status_code==200
    assert client.post("/api/chat/stream",json={"job_id":jid}).status_code==200
    assert client.post("/api/documents/read", json={"url":URL,"job_id":jid}).status_code==409


def test_accept_only_fresh_download(tmp_path,monkeypatch):
    from app.services import yuque_agent, review_files
    from pathlib import Path
    import time
    monkeypatch.setattr(Path,"home",lambda:tmp_path)
    root=tmp_path/"Downloads"
    root.mkdir()
    previous=root/"说明.txt"
    previous.write_text("旧版")
    time.sleep(.025)
    def exchange(owner,url,file):
        (root/"说明 (1).txt").write_text("新版")
        return dict(file,started=True)
    monkeypatch.setattr(yuque_agent,"_exchange",exchange)
    file=review_files.yuque_files([{"name":"说明.txt","size":"6 B"}],MOVED)[0]
    assert yuque_agent._legacy_local_download('owner',URL,file)=="新版".encode()
    assert previous.read_text()=="旧版"
    link=root/"link.txt"
    link.symlink_to(previous)
    with pytest.raises(ext.SourceError):
        yuque_agent._completed([link],0,6,.01)
    with pytest.raises(ext.SourceError):
        yuque_agent._candidate_paths(root,"../说明.txt")
    with pytest.raises(ext.SourceError):
        yuque_agent._completed([previous],0,700,.2)


def test_file_selection_restores_without_repeating(client, agent, monkeypatch):
    monkeypatch.setattr("app.services.review_files.YUQUE_AUTO_DOWNLOAD", True)  # legacy transport
    from app.services import yuque_agent
    story=agent('/api/zentao/story',{"url":"4853"},text="页面正文",files=FILES).json()
    jobpath="/api/jobs/"+story["job_id"]
    keys=[f['key'] for f in story['sources'][1]['files']]
    monkeypatch.setattr(yuque_agent,"download",lambda *_:"演示".encode())
    req={"pending":keys,"selected":[keys[0]]}
    reply=client.post(jobpath+"/review-files",json=req).json()
    assert len(reply["attachment_ids"])==3
    assert client.post(jobpath+"/review-files",json=req).status_code==409
    card=client.get(jobpath).json()["messages"][0]["cards"][0]
    assert [f["status"] for f in card["sources"][1]["files"]]==["ok","pending"]
    assert client.post("/api/chat/stream",json={"job_id":story["job_id"]}).status_code==409


def test_legacy_local_socket_download_selected_only(client, agent, tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.review_files.YUQUE_AUTO_DOWNLOAD", True)  # legacy transport
    from app.services import yuque_agent
    monkeypatch.setattr(yuque_agent, "download", yuque_agent._legacy_local_download)
    from concurrent.futures import ThreadPoolExecutor
    from pathlib import Path
    from test_yuque_agent import SOCKET, ORIGIN
    from docx import Document
    from io import BytesIO
    import time
    doc=Document()
    doc.add_paragraph('停车场计费说明')
    buf=BytesIO()
    doc.save(buf)
    content=buf.getvalue()
    name="对接(1).docx"
    label=f'{len(content)/1000:.1f} kB'
    row=agent('/api/zentao/story',{"url":"4853"},text="",files=[dict(name=name,size=label),FILES[1]],path=MOVED).json()
    keys=[f["key"] for f in row["sources"][1]["files"]]
    root=tmp_path/"Downloads"
    root.mkdir()
    monkeypatch.setattr(Path,"home",lambda:tmp_path)
    with ThreadPoolExecutor(2) as pool, client.websocket_connect(SOCKET,headers=ORIGIN) as ws:
        ws.send_json({"token":client.headers["Authorization"].split()[1]})
        channel=ws.receive_json()["reader"]
        result=pool.submit(client.post,f'/api/jobs/{row["job_id"]}/review-files',
                           json={"pending":keys,"selected":keys[:1]},headers={"X-KasiQA-Reader":channel})
        req=pool.submit(ws.receive_json).result(timeout=4)
        assert req["url"]==URL and req["file"]==dict(index=0,path=MOVED,name=name,size=label)
        time.sleep(.02)
        (root/name).write_bytes(content)
        ws.send_json(dict(id=req["id"],started=True,path=MOVED,name=name,size=label))
        files=result.result(timeout=6).json()["sources"][1]["files"]
        assert [f["status"] for f in files]==["ok","pending"]
        with SessionLocal() as db:
            assert "停车场计费说明" in db.get(Attachment,files[0]["attachment_id"]).extracted_text


def test_manual_yuque_upload_and_old_client_rejected(client, agent, monkeypatch):
    from app.services import yuque_agent
    monkeypatch.setattr(yuque_agent, "download", lambda *_: pytest.fail("unexpected Yuque download"))
    row = agent("/api/zentao/story", {"url":"4853"}, text="", files=FILES).json()
    job = "/api/jobs/" + row["job_id"]
    keys = [f["key"] for f in row["sources"][1]["files"]]
    review = job + "/review-files"
    stale = client.post(review, json={"pending":keys, "selected":keys[:1], "skip_rest":True})
    assert stale.status_code == 422 and "自行下载" in stale.json()["detail"]
    endpoint = review + "/" + keys[0] + "/upload"
    def upload(name, data):
        return client.post(endpoint, files={"file":(name, data)})
    assert client.post(review+"/bad/upload",files={"file":("平台说明.txt",b"123456")}).status_code==409
    assert upload("另一个文件.txt", b"123456").status_code==422
    assert upload("平台说明.txt", b"").status_code==422
    assert upload("平台说明.txt", b"      ").status_code==422
    # Rounded manifest sizes must not reject otherwise valid uploads.
    saved = upload("平台说明 (1).txt", "说明内容".encode())
    assert saved.status_code == 200, saved.text
    card = saved.json()
    files = card["sources"][1]["files"]
    assert [f["status"] for f in files] == ["ok","pending"]
    assert files[0]["chars"] == 4 and files[0]["actual_bytes"] == 12
    assert files[0]["manual"] and files[0]["attachment_id"] in card["attachment_ids"]
    with SessionLocal() as db:
        att = db.get(Attachment, files[0]["attachment_id"])
        assert att.source_url == URL and att.extracted_text=="说明内容" and att.kind=="prd"
    assert upload("平台说明.txt", "说明".encode()).status_code == 409
    assert client.get(job).json()["messages"][0]["cards"][0]["attachment_ids"] == card["attachment_ids"]
    assert client.post(review,json={"pending":keys[1:],"selected":[],"skip_rest":True}).status_code==200
    assert client.post("/api/chat/stream", json={"job_id":row["job_id"]}).status_code==200


def test_manual_file_scoped_to_current_job(client, agent):
    from test_jobs import story_fixture
    a = agent("/api/documents/read", {"job_id":story_fixture(),"url":URL}, files=FILES,text="").json()["review"]
    b = agent("/api/documents/read", {"job_id":story_fixture(),"url":URL}, files=FILES,text="").json()["review"]
    key = a["sources"][-1]["files"][0]["key"]
    def submit(card):
        return client.post(f"/api/jobs/{card['job_id']}/review-files/{key}/upload",
                           files={"file":("平台说明.txt","说明".encode())})
    assert submit(b).status_code == 409
    assert submit(a).status_code == 200
    assert client.get("/api/jobs/"+b["job_id"]).json()["messages"][0]["cards"][0]["attachment_ids"] == b["attachment_ids"]
