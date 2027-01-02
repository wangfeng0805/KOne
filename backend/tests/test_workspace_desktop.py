"""Installer tests use only ephemeral roots, ports and test data."""
import http.client
import json
import plistlib
import threading
from pathlib import Path

from app.config import settings
from test_core import client
from runner import workspace_desktop as desk


def test_first_connection_only_proposes_an_origin():
    with desk.pair_server(0) as server:
        port = server.server_port
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        def post(origin, path='/challenge', host=None):
            conn = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
            try:
                conn.request("POST", path, b"{}", headers={
                    "Host": host or f"127.0.0.1:{port}", "Origin": origin, "Content-Type":"application/json"})
                res = conn.getresponse()
                return res.status, json.loads(res.read())
            finally:
                conn.close()
        try:
            for invalid in ("http://192.168.1.12", "null", "https://evil:65536", "https://a/b"):
                assert post(invalid)[0] == 403
            assert post("https://example.org", "/execute")[0] == 403
            assert post("https://example.org", host="evil")[0] == 403
            assert server.proposals.empty()
            assert post("https://example.org") == (200, {"pairing":True})
            assert server.proposals.get_nowait() == "https://example.org"
        finally:
            server.shutdown()


def test_autostart_uses_installed_path_and_exact_site(tmp_path):
    target = tmp_path / "测试 文件" / "KasiOne.exe"
    origin = 'https://office.example:8443'
    command = desk.windows_command(target, origin)
    assert command == f'"{target}" --background {origin}'
    agent = plistlib.loads(desk.launch_agent(target, origin))
    assert agent["RunAtLoad"] and agent["ProgramArguments"] == [str(target), "--background", origin]
    assert 'KeepAlive' not in agent
    for bad in ['http://test', 'https://test/x', 'https://test --other']:
        import pytest
        with pytest.raises(ValueError):
            desk.windows_command(target, bad)
        with pytest.raises(ValueError):
            desk.launch_agent(target, bad)


def test_download_inventory_only_serves_published_installers(client):
    url = "/api/workspace-device/installers"
    assert client.get(url).json() == []
    assert client.get(url + "/windows").status_code == 404
    folder = Path(settings.DATA_DIR)/'workspace-installers'
    folder.mkdir(exist_ok=True)
    exe = folder/'KasiOne-Setup.exe'
    exe.write_bytes(b'MZfixture')
    try:
        assert client.get(url).json() == ["windows"]
        response = client.get(url+"/windows")
        assert response.content == exe.read_bytes()
        assert 'attachment' in response.headers['content-disposition']
        assert client.get(url+'/unpublished').status_code == 404
        assert client.get(url+'/mac-arm64').status_code == 404
    finally:
        exe.unlink()


def test_install_into_personal_mac_folder_without_changing_real_login(monkeypatch, tmp_path):
    import sys
    if sys.platform != "darwin":
        return
    from unittest.mock import Mock
    exe = tmp_path / "image/KasiOne.app/Contents/MacOS/KasiOne"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"sample")
    monkeypatch.setattr(desk.sys, "executable", str(exe))
    monkeypatch.setenv("HOME", str(tmp_path))
    import subprocess
    from types import SimpleNamespace
    launch = Mock()
    def run(args, check):
        if args[0] == '/usr/bin/ditto':
            subprocess.run(args, check=check)
    monkeypatch.setattr(desk, "subprocess", SimpleNamespace(run=run, Popen=launch, DEVNULL=-3))
    desk.install("https://work.example")
    path = tmp_path / "Applications/KasiOne.app/Contents/MacOS/KasiOne"
    assert path.read_bytes() == b"sample"
    plist = tmp_path / "Library/LaunchAgents/com.kasione.workspace.plist"
    assert launch.call_args.args[0] == plistlib.loads(plist.read_bytes())["ProgramArguments"]
    assert launch.call_args.args[0][0] == str(path)
