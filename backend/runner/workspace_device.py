"""Run on the user's machine, never on the KASI web host. Python 3.10+."""
import argparse
import hashlib
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import secrets
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, ProxyHandler, Request
from urllib.error import HTTPError

if __package__:
    from .workspace_index import Index
else:
    from workspace_index import Index

PORT = 17863


def site(value):
    url = urlsplit(value)
    if (not re.fullmatch(r"https?://[a-zA-Z0-9.-]+(?::[0-9]+)?", value)
            or not url.hostname or url.port == 0
            or (url.scheme != "https" and url.hostname not in {"localhost", "127.0.0.1"})):
        raise ValueError("请指定工作台的 HTTPS 来源或本机调试地址")
    return value.lower()


def _pick(title, files):
    # Tk must run on its main thread, including on macOS. Use a short-lived
    # child rather than giving HTTP handlers any way of taking filesystem paths.
    code = """import json, sys, tkinter as tk
from tkinter import filedialog
root=tk.Tk()
root.withdraw()
chosen = (filedialog.askopenfilenames(title=sys.argv[1]) if sys.argv[2] == "files"
          else filedialog.askdirectory(title=sys.argv[1], mustexist=True))
print(json.dumps(chosen))
"""
    try:
        result = subprocess.run([sys.executable, "-I", "-X", "utf8", "-c", code, title,
                                 "files" if files else "folder"],
                                check=True, timeout=180, capture_output=True)
        return json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise ValueError("无法打开本机选择器，请检查 Python 的 tkinter 组件或重试") from None


def pick_folder(title):
    return _pick(title, False)


def pick_files(title):
    return _pick(title, True)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Device:
    validate_site = staticmethod(site)

    def __init__(self, origin, storage, picker=pick_folder, file_picker=pick_files):
        self.origin = self.validate_site(origin)
        self.storage = storage
        self.picker = picker
        self.file_picker = file_picker
        self.nonces = {}
        self.choices = {}
        self.lock = threading.Lock()
        self.requests = threading.Lock()
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def challenge(self):
        now = time.monotonic()
        with self.lock:
            self.nonces = {n:t for n,t in self.nonces.items() if t > now}
            if len(self.nonces) >= 128:
                raise PermissionError
            nonce = secrets.token_hex(24)
            self.nonces[nonce] = now+45
        return {"nonce": nonce}

    def verify(self, ticket, nonce):
        request = Request(self.origin+"/api/workspace-device/verify",
                          data=json.dumps(dict(ticket=ticket, nonce=nonce)).encode(),
                          headers={"Content-Type":"application/json"})
        try:
            with self.opener.open(request, timeout=8) as response:
                return json.loads(response.read(4096))
        except HTTPError as exc:
            raise PermissionError from exc

    def _choose(self, action, who, scope):
        # Register before opening the native dialog. Clear can invalidate an
        # in-flight selection without blocking any other account or project.
        key = scope, secrets.token_hex(24)
        with self.lock:
            now = time.monotonic()
            self.choices = {k:v for k,v in self.choices.items() if v[0] > now}
            self.choices[key] = (now + 185, None, None, None)
        try:
            title = f'仅供 {who["username"]} · {who["name"]} 只读检索，选择授权'
            if action == "choose_files":
                chosen = self.file_picker(title+"文件（可多选）")
            else:
                folder = self.picker(title+"文件夹")
                chosen = [folder] if folder else []
            if not chosen:
                return {"choice": ""}
            try:
                identities = [(info.st_dev, info.st_ino) for info in (Path(p).lstat() for p in chosen)]
            except OSError:
                raise ValueError("选择的资料已变化，请重新选择") from None
            # No absolute path leaves this process. The page must still be signed
            # in as the same user and present a new ticket after the picker closes.
            with self.lock:
                if key not in self.choices:
                    raise PermissionError
                self.choices[key] = (time.monotonic()+45, action, chosen, identities)
            return {"choice": key[1]}
        finally:
            with self.lock:
                if key in self.choices and self.choices[key][1] is None:
                    del self.choices[key]

    def execute(self, data):
        payload = dict(data)
        batch = payload.pop("items", None)
        if batch is not None:
            if (payload.get("action") != "validate" or not isinstance(batch,list)
                or not 1 <= len(batch) <= 5 or any(
                    not isinstance(row,dict) or set(row) != {"root_id","path","version"}
                    or not all(isinstance(value,str) and value for value in row.values()) for row in batch)):
                raise ValueError("请重新选择来源")
        if any(not isinstance(v,str) for v in payload.values()):
            raise ValueError("参数无效")
        ticket, nonce, action = (payload.pop(k, "") for k in ("ticket", "nonce", "action"))
        with self.lock:
            if not ticket or self.nonces.pop(nonce, 0) <= time.monotonic():
                raise PermissionError
        fields = {"scan": set(), "choose": set(), "choose_files": set(), "recall":{"query"},
                  "add":{"choice"}, "remove":{"root_id"}, "forget":set(), "clear": set(),
                  "validate":set(), "pin":{"root_id","path","version"}, "unpin":{"root_id","path"},
                  "ack":{"fingerprint"}, "search":{"query"}, "read":{"root_id","path","version"}}
        if fields.get(action) != set(payload) or (action in ("read","ack") and not all(payload.values())):
            raise ValueError("不支持的本机操作")
        def identity():
            user = self.verify(ticket, nonce)
            return user, hashlib.sha256((self.origin+"|"+user["scope"]).encode()).hexdigest()

        if action in ("choose", "choose_files"):
            return self._choose(action, *identity())
        with self.requests:
            # A slow scan may have held the lock past ticket expiry.
            _, scope = identity()
            index = Index(self.storage, scope)
            if action == "add":
                with self.lock:
                    grant = self.choices.pop((scope, payload["choice"]), None)
                if not grant or not grant[1] or grant[0] <= time.monotonic():
                    raise PermissionError
                _, selection, chosen, expected = grant
                if selection == "choose_files":
                    return index.add_files(chosen, expected)
                return index.add(chosen[0], expected_identity=expected[0])
            if action == "validate":
                if not batch:
                    raise ValueError("请重新选择来源")
                return index.validate(batch)
            if action == "pin":
                return index.pin(**payload)
            if action == "unpin":
                return index.unpin(**payload)
            if action == "recall":
                return index.recall(payload["query"])
            if action == "search":
                return {**index.search(payload["query"]), "status":index.status()}
            if action == "read":
                return index.read(**payload)
            if action == "clear":
                with self.lock:
                    self.choices = {k:v for k,v in self.choices.items() if k[0] != scope}
                return index.clear()
            if action == "remove":
                return index.remove(payload["root_id"])
            if action == "ack":
                return index.ack(payload["fingerprint"])
            if action == "forget":
                return index.forget()
            return index.scan()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def allowed(self):
        return (self.headers.get("Host") == "127.0.0.1:"+str(self.server.server_port)
                and self.headers.get("Origin") == self.server.device.origin
                and (self.path in ("/challenge","/execute")
                     or (self.path == "/update" and getattr(self.server, "updater", None) is not None)))

    def reply(self, status, value):
        data = json.dumps(value, ensure_ascii=False).encode()
        self.send_response(status)
        if self.allowed():
            self.send_header("Access-Control-Allow-Origin", self.server.device.origin)
            self.send_header("Access-Control-Allow-Headers","Content-Type")
            self.send_header("Access-Control-Allow-Methods","POST")
            self.send_header("Access-Control-Allow-Private-Network","true")
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Type","application/json; charset=utf-8")
        self.send_header("Content-Length",str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_OPTIONS(self):
        self.reply(200 if self.allowed() else 403, {})

    def do_POST(self):
        if not self.allowed() or self.headers.get_content_type() != "application/json":
            return self.reply(403,{})
        try:
            size = int(self.headers.get("Content-Length","0"))
            if not 0 < size <= 32768:
                return self.reply(400,{})
            body = json.loads(self.rfile.read(size))
            if not isinstance(body,dict):
                return self.reply(400,{})
            device = self.server.device
            updater = getattr(self.server, "updater", None)
            if self.path == "/update":
                if body == {"check": True}:
                    updater.probe.set()
                elif not updater.start(body.get("version")):
                    return self.reply(409, {"detail":"助手忙碌或版本已变化，请稍后重试"})
                result = updater.snapshot()
            elif self.path == "/challenge":
                result = {**device.challenge(), "capabilities": ["choose_files", "recall", "clear"]}
                if updater:
                    result["desktop"] = updater.snapshot()
            elif updater:
                with updater.operation():
                    result = device.execute(body)
            else:
                result = device.execute(body)
        except PermissionError:
            return self.reply(403,{"detail":"授权已失效，请重新检查连接"})
        except ValueError as exc:
            return self.reply(400,{"detail":str(exc)[:120]})
        except Exception:
            return self.reply(503,{"detail":"本机索引或工作台连接不可用，请检查后刷新"})
        self.reply(200,result)


def serve(device, port=PORT):
    server = ThreadingHTTPServer(("127.0.0.1",port), Handler)
    server.device = device
    with server:
        print(f"本地助手已启动 · {device.origin} · 127.0.0.1:{server.server_port} · Ctrl+C 停止",flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--origin", required=True, type=site, help="工作台地址，例如 https://kasi.example.com")
    serve(Device(parser.parse_args().origin, Path.home()/".kasi-workspace"))
