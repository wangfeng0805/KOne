"""Signed update contracts. No network, real install path, login changes or user files."""
import hashlib
import io
import json
import threading
from pathlib import Path

import pytest
from nacl.signing import SigningKey
from runner import workspace_update as up


def signed(key, blob=b'new', version='1.10.1', system='windows'):
    data = up.metadata(system, version, len(blob), hashlib.sha256(blob).hexdigest())
    return up.sign(data, key)


def test_only_signed_matching_platform_and_strictly_newer_version(monkeypatch):
    key = SigningKey.generate()
    monkeypatch.setattr(up, 'PUBLIC', bytes(key.verify_key))
    raw = signed(key)
    assert up.verify(raw, 'windows', '1.9.9')['version']=='1.10.1'
    assert up.verify(raw, 'windows', '1.10.1') is None
    assert up.verify(raw, 'windows', '2.0.0') is None
    for bad in (signed(SigningKey.generate()), raw.replace(b'1.10.1', b'9.10.1'),
                signed(key,system='mac-arm64'), raw[:-1], b'[]', b'{}'):
        with pytest.raises(ValueError):
            up.verify(bad, 'windows', '1.0.0')
    for bad in ('01.1.2','v1','1.0.0-beta','1.2.3/..'):
        with pytest.raises(ValueError):
            up.version(bad)


def test_bounded_download_rejects_tampering_and_truncation(tmp_path):
    data=up.metadata('mac-arm64','1.1.1',3,hashlib.sha256(b'abc').hexdigest())
    path=tmp_path/'download'
    for blob in (b'a',b'abcx',b'bad'):
        with pytest.raises(ValueError):
            up.receive(io.BytesIO(blob), path, data)
        assert not path.exists()
    up.receive(io.BytesIO(b'abc'),path,data)
    assert path.read_bytes()==b'abc'


@pytest.mark.parametrize('mac',[False,True])
@pytest.mark.parametrize('success',[False,True])
def test_install_restarts_or_restores_old_program_without_touching_binding(tmp_path,mac,success):
    target=tmp_path/('KasiOne.app' if mac else 'KasiOne.exe')
    work=tmp_path/'work'
    work.mkdir()
    candidate=work/target.name
    for app,blob in [(target,b'old'),(candidate,b'new')]:
        if mac:
            app.mkdir()
        (app/'binary' if mac else app).write_bytes(blob)
    binding=tmp_path/'lan.json'
    binding.write_bytes(b'kept')
    launches=[]
    def launch(program,verify):
        launches.append((program/'binary' if mac else program).read_bytes())
        return success if verify else True
    assert up.replace_and_start(target,candidate,launch,timeout=.2) is success
    assert launches==([b'new'] if success else [b'new',b'old'])
    assert binding.read_bytes()==b'kept'
    assert (target/'binary' if mac else target).read_bytes()==launches[-1]


def test_locked_target_does_not_erase_installed_program(tmp_path,monkeypatch):
    target=tmp_path/'KasiOne.exe'
    target.write_bytes(b'old')
    work=tmp_path/'work'
    work.mkdir()
    staged=work/'new'
    staged.write_bytes(b'new')
    def locked(*args):
        raise PermissionError()
    monkeypatch.setattr(Path,'rename',locked)
    launches=[]
    assert not up.replace_and_start(target,staged,lambda *a:launches.append(a),timeout=0)
    assert target.read_bytes()==b'old'
    assert launches==[(target,False)]


def test_no_install_until_click_and_idle(tmp_path,monkeypatch):
    key=SigningKey.generate()
    monkeypatch.setattr(up,'PUBLIC',bytes(key.verify_key))
    calls=[]
    seen=threading.Event()
    agent=up.Updater('http://10.0.0.2','lan',lambda *a:None)
    monkeypatch.setattr(agent,'fetch',lambda kind:io.BytesIO(signed(key,system=agent.system)))
    monkeypatch.setattr(agent,'stage',lambda data: (calls.append(data['version']),seen.set()))
    agent.check()
    assert agent.snapshot()['latest']=='1.10.1' and not calls
    with agent.operation():
        assert not agent.start('1.10.1')
    assert not agent.start('0.0.1')
    assert agent.start('1.10.1')
    assert not agent.start('1.10.1')
    assert seen.wait(2) and calls==['1.10.1']


def test_update_control_same_origin_and_lan_only_matching_version(tmp_path, monkeypatch):
    from http.client import HTTPConnection
    from runner.workspace_device import ThreadingHTTPServer, Handler, Device
    from runner.workspace_lan import process_command
    origin = "https://example.test"
    agent = up.Updater(origin, origin, lambda *_: None)
    agent.available = {"version":"1.2.3"}
    agent.state = "available"
    monkeypatch.setattr(agent, "stage", lambda data: None)
    with ThreadingHTTPServer(("127.0.0.1",0), Handler) as server:
        server.device = Device(origin, tmp_path)
        server.updater = agent
        threading.Thread(target=server.serve_forever, daemon=True).start()
        def request(path, data, site=origin):
            client = HTTPConnection(*server.server_address, timeout=3)
            client.request('POST',path,json.dumps(data),{"Origin":site,"Content-Type":"application/json"})
            reply = client.getresponse()
            return reply.status,json.loads(reply.read())
        assert request('/challenge',{})[1]['desktop']['latest']=='1.2.3'
        assert request('/update',{'version':'1.2.3'},'https://other.test')[0]==403
        assert request('/update',{'version':'1.2.4'})[0]==409
        assert request('/update',{'check':True})[0]==200 and agent.probe.is_set()
        with agent.operation():
            assert not process_command(None,{'update':'1.2.3'}, {},None,agent)['accepted']
        assert request('/update',{'version':'1.2.3'})[0]==200
        assert not process_command(None,{'update':'1.2.3'}, {},None,agent)['accepted']
        server.shutdown()
