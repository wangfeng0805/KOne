"""No real user folders, login tokens forwarded to localhost or external AI calls."""
import io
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
                    response.read()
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
