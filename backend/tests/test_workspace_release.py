from nacl.signing import SigningKey
import pytest
from test_core import client
from app.config import settings
from runner import workspace_update as up
from runner.desktop_release import INSTALLERS
from scripts.sign_workspace import publish


def test_only_official_matching_installer_can_be_advertised(client, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, 'DATA_DIR', tmp_path)
    path = tmp_path / 'workspace-installers'
    path.mkdir()
    api = '/api/workspace-device/updates/'
    key = SigningKey.generate()
    monkeypatch.setattr(up,'PUBLIC',bytes(key.verify_key))
    for system, name in INSTALLERS.items():
        (path/name).write_bytes(system.encode())
        assert client.get(api+system).status_code == 404
    with pytest.raises(ValueError):
        publish(path, SigningKey.generate())
    publish(path, key)
    for system, name in INSTALLERS.items():
        res = client.get(api+system)
        assert res.status_code == 200 and res.headers['cache-control']=='no-store'
        assert up.verify(res.content, system,'0.0.0')['version']==up.VERSION
        assert up.verify(res.content, system) is None
        (path/name).write_bytes(b'?' * len(system))
        assert client.get(api+system).status_code == 404
        (path/name).write_bytes(system.encode())
        (path/(system+'.json')).write_bytes(res.content.replace(b'KasiOne',b'KasiTwo'))
        assert client.get(api+system).status_code == 404
    assert set(INSTALLERS)=={'windows','mac-arm64'}
    (path/'KasiOne-Intel.dmg').write_bytes(b'legacy')
    assert set(client.get('/api/workspace-device/installers').json())==set(INSTALLERS)
    assert client.get('/api/workspace-device/installers/mac-intel').status_code==404
    assert client.get(api+'mac-intel').status_code==404
    assert client.get(api+'linux').status_code==404
