"""No real user folders, login tokens forwarded to localhost or external AI calls."""
import io
import json
import zipfile

import pytest

from test_core import client
from test_delivery import member
from app.db import SessionLocal
from app.services.delivery import Project
from runner.workspace_device import Device, site

API = "/api/workspace-device"


def test_product_ticket_is_not_login_and_rechecks_membership(client):
    uid, headers = member("device_reader")
    other, denied = member("device_outsider")
    with SessionLocal() as db:
        team = Project(product="本地资料测试", title="日常研发",
                       settings={"kind":"product","roles":{str(uid):["测试"]},"library_id":1})
        db.add(team)
        db.commit()
        pid = team.id
    body = dict(project_id=pid, library_id=1, nonce="f"*48)
    assert client.post(API+"/ticket", json=body, headers=denied).status_code == 403
    assert client.post(API+"/ticket", json={**body,"user_id":other}, headers=headers).status_code == 422
    answer = client.post(API+"/ticket", json=body, headers=headers)
    assert answer.status_code == 200, answer.text
    token = answer.json()["ticket"]
    assert client.get("/api/auth/me",headers={"Authorization":"Bearer "+token}).status_code == 401
    verify = lambda t,n:client.post(API+"/verify",json={"ticket":t,"nonce":n})
    assert verify(token,"d"*48).status_code == 403
    assert verify(headers["Authorization"].split()[1],body["nonce"]).status_code == 403
    res = verify(token,body["nonce"])
    assert res.status_code == 200 and res.json()["username"]=="device_reader"
    assert "no-store" in res.headers["cache-control"]
    admin_ticket = client.post(API+"/ticket", json=body).json()["ticket"]
    assert verify(admin_ticket,body["nonce"]).json()["scope"] != res.json()["scope"]
    with SessionLocal() as db:
        db.get(Project,pid).settings={"kind":"product","roles":{},"library_id":1}
        db.commit()
    assert verify(token,body["nonce"]).status_code == 403
    bundle=client.get(API+"/kasi-workspace.pyz")
    assert set(zipfile.ZipFile(io.BytesIO(bundle.content)).namelist()) == {"__main__.py","workspace_index.py"}


def test_device_requires_fresh_ticket_and_local_picker(tmp_path):
    origin = site("http://127.0.0.1:8000")
    for unsafe in ("http://example.org", "https://host:123/path", "https://xy@localhost", "file:///"):
        with pytest.raises(ValueError):
            site(unsafe)
    root = tmp_path/"资料"
    root.mkdir()
    (root/"退款.txt").write_text("保留退款记录",encoding="utf8")
    device = Device(origin,tmp_path/"state",lambda title:root)
    device.verify=lambda ticket,nonce:dict(scope=ticket,username="pm",name="订单管理")
    def call(action,scope="owner",**args):
        nonce=device.challenge()["nonce"]
        return device.execute(dict(action=action,ticket=scope,nonce=nonce,**args))
    with pytest.raises(ValueError):
        call("add",path=str(root))
    choice=call("choose")["choice"]
    with pytest.raises(PermissionError):
        call("add","other",choice=choice)
    nonce=device.challenge()["nonce"]
    request=dict(action="add",ticket="owner",nonce=nonce,choice=choice)
    status=device.execute(request)
    with pytest.raises(PermissionError):
        device.execute(request)
    assert status["count"]==1
    rid=status["roots"][0]["id"]
    assert call("scan","other")["roots"]==[]
    with pytest.raises(ValueError):
        call("read","other",root_id=rid,path="退款.txt",version="unknown")
    result=call("search",query="退款")["results"][0]
    assert "保留" in result["text"]
    assert call("read",root_id=rid,path=result["path"],version=result["version"])["text"]=="保留退款记录"
    assert call("remove",root_id=rid)["count"]==0
    assert call("search",query="退款")["results"]==[]


def test_packaged_runner_and_loopback_restrictions(client,tmp_path):
    import subprocess
    import sys
    import http.client
    import threading
    from runner.workspace_device import Handler, ThreadingHTTPServer

    helper=tmp_path/"kasi-workspace.pyz"
    helper.write_bytes(client.get(API+"/kasi-workspace.pyz").content)
    result=subprocess.run([sys.executable,"-I",str(helper),"--help"],cwd=tmp_path,
                          text=True,capture_output=True,timeout=10)
    assert result.returncode==0 and "--origin" in result.stdout, result.stderr
    origin="https://workspace.example"
    with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
        server.device=Device(origin,tmp_path/"data")
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            def post(**headers):
                conn=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=3)
                try:
                    conn.request("POST","/challenge",b'{}',headers={
                        "Origin":origin,"Content-Type":"application/json",**headers})
                    response=conn.getresponse()
                    reply = json.loads(response.read())
                    if response.status == 200:
                        assert {"choose_files", "recall", "clear"} <= set(reply["capabilities"])
                    return response.status,response.getheader("Access-Control-Allow-Origin")
                finally:
                    conn.close()
            assert post()==(200,origin)
            assert post(Origin="https://other.example")== (403,None)
            assert post(Host="alias.example")== (403,None)
            assert post(**{"Content-Type":"text/plain"})[0]==403
        finally:
            server.shutdown()
            thread.join()


def test_folder_swapped_before_confirm_and_lock_before_verify(tmp_path):
    folder=tmp_path/"docs"
    folder.mkdir()
    device=Device("https://workspace.example", tmp_path/"storage",lambda _:folder)
    checks=[]
    def auth(ticket,nonce):
        checks.append(device.requests.locked())
        return dict(scope="qa",username="qa",name="订单管理")
    device.verify=auth
    def call(action,**kw):
        return device.execute(dict(action=action,ticket="qa",**device.challenge(),**kw))
    grant=call("choose")
    folder.rename(tmp_path/"old")
    folder.mkdir()
    with pytest.raises(ValueError):
        call("add",**grant)
    assert call("scan")["count"]==0
    assert checks==[False,True,True]


def test_file_picker_batch_is_scoped_single_use_and_atomic(tmp_path):
    docs = [tmp_path / "次卡规则.md", tmp_path / "次卡流程.md"]
    for doc in docs:
        doc.write_text("核销次数")
    (tmp_path / "其他.md").write_text("私人文档")
    device = Device("https://workspace.example", tmp_path / "storage", file_picker=lambda _: docs)
    device.verify = lambda ticket, _: dict(scope=ticket, username="qa", name="会员卡相关")

    def call(action, scope="home/qa/1", **kw):
        return device.execute(dict(action=action, ticket=scope, **device.challenge(), **kw))

    with pytest.raises(ValueError):
        call("choose_files", path=str(tmp_path))
    grant = call("choose_files")
    assert set(grant) == {"choice"} and str(tmp_path) not in grant["choice"]
    with pytest.raises(PermissionError):
        call("add", "home/qa/2", **grant)
    docs[1].rename(tmp_path / "原文.md")
    docs[1].write_text("变更后的核销次数")
    with pytest.raises(ValueError):
        call("add", **grant)
    assert not call("scan")["roots"]
    grant = call("choose_files")
    status = call("add", **grant)
    assert status["count"] == 2 and all(r["kind"] == "file" for r in status["roots"])
    with pytest.raises(PermissionError):
        call("add", **grant)
    assert not call("search", query="私人")["results"]
    assert len(call("search", query="核销次数")["results"]) == 2
    assert not call("scan", "home/other/1")["roots"]
    device.file_picker = lambda _: ()
    assert call("choose_files") == {"choice": ""}


def test_recall_does_not_expose_unrelated_text_or_history(tmp_path):
    root = tmp_path / "会员卡相关"
    root.mkdir()
    (root / "规则.md").write_text("转赠次卡后不可再次转赠")
    other = root / "无关.md"
    other.write_text("旧版本个人业务资料")
    device = Device("https://workspace.example", tmp_path / "index", picker=lambda _: root)
    device.verify = lambda *args: dict(scope="qa", username="qa", name="会员卡相关")

    def call(action, **kw):
        return device.execute(dict(action=action, ticket="qa", **device.challenge(), **kw))

    call("add", **call("choose"))
    call("search", query="前一个问题")
    other.write_text("新版本个人业务资料")
    result = call("recall", query="次卡转赠")
    assert result["status"]["count"] == 2 and len(result["results"]) == 1
    assert "个人业务资料" not in str(result) and "前一个问题" not in str(result)
    assert call("scan")["history"] == ["前一个问题"]


def test_clear_forgets_only_current_scope_including_pending_selections(tmp_path):
    docs = tmp_path / "会员卡资料"
    docs.mkdir()
    selected = tmp_path / "规则.md"
    selected.write_text("流程说明")
    example = docs / "次卡.md"
    example.write_text("初版核销规则")
    device = Device("https://workspace.example", tmp_path / "store",
                    picker=lambda _: docs, file_picker=lambda _: [selected])
    device.verify = lambda ticket, _: dict(scope=ticket, username="qa", name="会员卡相关")

    def call(action, scope="mine", **kw):
        return device.execute(dict(action=action, ticket=scope, **device.challenge(), **kw))

    call("add", "other", **call("choose", "other"))
    call("add", **call("choose"))
    call("add", **call("choose_files"))
    item, = call("search", query="核销")["results"]
    call("pin", **{k: item[k] for k in ("root_id", "path", "version")})
    example.write_text("新版核销规则")
    assert call("scan")["changes"]
    pending = call("choose_files")
    other_pending = call("choose_files", "other")
    with pytest.raises(ValueError):
        call("clear", scope_id="other")
    state = call("clear")
    for key in ("roots", "changes", "pins", "history", "related"):
        assert state[key] == []
    assert not state["count"] and not call("scan")["roots"]
    assert call("clear")["count"] == 0
    with pytest.raises(PermissionError):
        call("add", **pending)
    assert call("add", "other", **other_pending)["count"] == 2
    assert example.read_text() == "新版核销规则"
    assert selected.read_text() == "流程说明"


def test_clear_invalidates_file_prompt_still_open(tmp_path):
    doc = tmp_path / "说明.md"
    doc.write_text("次卡")
    device = Device("https://workspace.example", tmp_path / "storage")
    device.verify = lambda *args: dict(scope="mine", username="qa", name="会员卡相关")

    def call(action):
        return device.execute(dict(action=action, ticket="qa", **device.challenge()))

    def select(_):
        call("clear")
        return [doc]

    device.file_picker = select
    with pytest.raises(PermissionError):
        call("choose_files")
    assert not device.choices and not call("scan")["roots"]
