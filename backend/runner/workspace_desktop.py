"""Per-user graphical installer and login helper. No browser session is stored here."""
import http.client
import json
import os
from pathlib import Path
import plistlib
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time

if __package__:
    from .workspace_device import Device, Handler, PORT, ThreadingHTTPServer, site
else:
    from workspace_device import Device, Handler, PORT, ThreadingHTTPServer, site

LABEL = "com.kasione.workspace"
NAME = "KasiOne"
TITLE = "KASI ONE 本地助手"


class PairHandler(Handler):
    """Only during interactive setup. No nonce, ticket, index or file API."""
    def allowed(self):
        origin = self.headers.get("Origin", "")
        try:
            return (self.path == "/challenge" and len(origin) <= 255
                    and self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"
                    and site(origin) == origin)
        except ValueError:
            return False

    def reply(self, status, value):
        self.send_response(status)
        if self.allowed():
            self.send_header("Access-Control-Allow-Origin", self.headers["Origin"])
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Methods", "POST")
            self.send_header("Access-Control-Allow-Private-Network", "true")
        data = json.dumps(value).encode()
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        if (not self.allowed() or self.headers.get_content_type() != "application/json"
                or self.headers.get("Content-Length") != "2" or self.rfile.read(2) != b"{}"):
            return self.reply(403, {})
        try:
            self.server.proposals.put_nowait(self.headers["Origin"])
        except queue.Full:
            pass
        self.reply(200, {"pairing": True})


def pair_server(port=PORT):
    server = ThreadingHTTPServer(("127.0.0.1", port), PairHandler)
    server.proposals = queue.Queue(maxsize=1)
    return server


def windows_command(target, origin):
    return f'"{target}" --background {site(origin)}'


def launch_agent(target, origin):
    return plistlib.dumps(dict(Label=LABEL, RunAtLoad=True,
                                ProgramArguments=[str(target), "--background", site(origin)]))


def install(origin):
    """Copy out of Downloads/the mounted image before registering at login."""
    origin = site(origin)
    exe = Path(sys.executable).resolve()
    if sys.platform == "win32":
        import winreg
        folder = Path(os.environ["LOCALAPPDATA"]) / NAME
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / (NAME + ".exe")
        if exe != target:
            with tempfile.TemporaryDirectory(dir=folder) as tmp:
                staged = Path(tmp) / target.name
                shutil.copy2(exe, staged)
                staged.replace(target)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER,
                              r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
            winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, windows_command(target, origin))
    elif sys.platform == "darwin":
        apps = Path.home() / "Applications"
        apps.mkdir(exist_ok=True)
        app = apps / (NAME + ".app")
        source = exe.parents[2]
        if source.name != app.name:
            raise ValueError("请从安装镜像打开 KasiOne.app")
        if source != app:
            with tempfile.TemporaryDirectory(dir=apps) as tmp:
                staged = Path(tmp) / app.name
                subprocess.run(["/usr/bin/ditto", str(source), str(staged)], check=True)
                subprocess.run(["/usr/bin/codesign", "--verify", "--deep", str(staged)], check=True)
                if app.exists():
                    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
                    if info.get("CFBundleIdentifier") != LABEL:
                        raise ValueError("应用程序目录里有同名应用，请先核对。")
                    app.rename(Path(tmp) / "previous.app")
                try:
                    staged.rename(app)
                except OSError:
                    if (Path(tmp) / "previous.app").exists():
                        (Path(tmp) / "previous.app").rename(app)
                    raise
        target = app / "Contents/MacOS" / NAME
        folder = Path.home() / "Library/LaunchAgents"
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            staged = Path(tmp) / (LABEL + ".plist")
            staged.write_bytes(launch_agent(target, origin))
            staged.replace(folder / staged.name)
    else:
        raise ValueError("暂仅支持 macOS 和 Windows")
    # A one-file PyInstaller child must own its extraction directory after setup exits.
    return subprocess.Popen([str(target), "--background", origin],
                            env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT":"1"},
                            cwd=target.parent, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def background(root, origin):
    from tkinter import filedialog
    # Native dialogs must run on the GUI thread. The frozen executable is not
    # a Python interpreter and cannot run the .pyz helper's -c picker.
    def pick(title, files):
        result = queue.Queue(1)
        def show():
            try:
                root.attributes("-topmost", True)
                result.put(filedialog.askopenfilenames(parent=root, title=title) if files else
                           filedialog.askdirectory(parent=root, title=title, mustexist=True))
            except Exception:
                result.put(None)
        root.after(0, show)
        choice = result.get(timeout=180)
        if choice is None:
            raise ValueError("无法打开系统选择窗口，请重试")
        return choice

    with ThreadingHTTPServer(("127.0.0.1", PORT), Handler) as server:
        server.device = Device(origin, Path.home()/".kasi-workspace",
                               picker=lambda title: pick(title, False),
                               file_picker=lambda title: pick(title, True))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        root.mainloop()


def connect(origin, port=PORT):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        conn.request("POST", "/challenge", b"{}", headers={
            "Origin":origin, "Content-Type":"application/json"})
        response = conn.getresponse()
        return response.status == 200 and len(json.loads(response.read(1024))["nonce"]) == 48
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
        return False
    finally:
        conn.close()


def setup(root):
    from tkinter import messagebox, ttk
    try:
        server = pair_server()
    except OSError:
        messagebox.showinfo(TITLE, "本地端口已被占用。请回到网页检查连接。如需重新安装，请先退出正在运行的助手。")
        return
    root.title(TITLE)
    root.resizable(False, False)
    root.attributes("-topmost", True)
    frame = ttk.Frame(root, padding=24)
    frame.pack()
    ttk.Label(frame, text="连接 KASI ONE", font=("", 16, "bold")).pack(anchor="w")
    label = ttk.Label(frame, text="请保持网页的「本地资料」或「工作空间」打开。\n等待网页连接，随后请核对站点地址。", padding=(0,16))
    label.pack()
    cancel = ttk.Button(frame, text="取消", command=root.quit)
    cancel.pack(anchor="e")
    root.protocol("WM_DELETE_WINDOW", root.quit)
    root.deiconify()
    start = time.monotonic()
    denied = set()
    approved = []

    def poll():
        if time.monotonic() - start > 300:
            messagebox.showinfo(TITLE, "未完成连接，请打开工作台的资料面板，允许浏览器访问本机后重新打开安装包。")
            root.quit()
            return
        if not server.proposals.empty():
            origin = server.proposals.get_nowait()
            if origin not in denied:
                if messagebox.askyesno(TITLE, f"请核对浏览器地址，只连接你信任的工作台。\n\n{origin}\n\n确认安装并随当前用户登录启动？\n文件和文件夹需另行选择授权。", parent=root, default="no"):
                    approved.append(origin)
                    root.quit()
                    return
                denied.add(origin)
                label.config(text="已拒绝该站点。等待其他站点，或取消后重新打开安装包。")
        root.after(250, poll)

    with server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        root.after(100, poll)
        root.mainloop()
        server.shutdown()
    if not approved:
        return
    origin = approved[0]
    label.config(text="正在安装并连接工作台…")
    cancel.pack_forget()
    root.update()
    child = install(origin)
    for _ in range(60):
        if child.poll() is not None:
            break
        if connect(origin):
            return
        time.sleep(.25)
        root.update_idletasks()
    raise ValueError("助手未能启动。请检查系统是否允许此应用在后台运行。")


def self_test():
    """Smoke-test the distributed binary without registering login items."""
    import docx, openpyxl, pypdf, tkinter.filedialog, certifi
    root = tkinter.Tk()
    root.withdraw()
    root.update_idletasks()
    root.destroy()
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        docs = base / "测试资料"
        docs.mkdir()
        doc = docx.Document()
        doc.add_paragraph("KasiOne document")
        doc.save(docs / "sample.docx")
        book = openpyxl.Workbook()
        book.active["A1"] = "KasiOne sheet"
        book.save(docs / "sample.xlsx")
        device = Device("https://test.example", base / "index", picker=lambda _:docs)
        device.verify = lambda *_: dict(scope="test", username="tester", name="Demo")
        def call(action, **kwargs):
            return device.execute(dict(action=action, nonce=device.challenge()["nonce"], ticket="test", **kwargs))
        result = call("add", **call("choose"))
        if result["count"] != 2:
            # Re-run against the two synthetic files only. Surface the exact
            # packaging/OS error that a normal scan reports as skipped.
            from workspace_index import _load, _stamp, _extract
            for path in docs.iterdir():
                stamp = _stamp(path.lstat())
                with path.open("rb") as stream:
                    opened = _stamp(os.fstat(stream.fileno()))
                if stamp != opened:
                    raise AssertionError((stamp, opened))
                _extract(_load(path, None, stamp), path.suffix[1:])
            raise AssertionError(result)
        assert len(call("search", query="KasiOne")["results"]) == 2
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            server.device = device
            threading.Thread(target=server.serve_forever, daemon=True).start()
            assert connect(device.origin, server.server_port)
            assert not connect("https://other.example", server.server_port)
            server.shutdown()


if __name__ == "__main__":
    import certifi
    os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    if sys.argv[1:] == ["--self-test"]:
        try:
            self_test()
        except Exception:
            import traceback
            Path("smoke-error.txt").write_text(traceback.format_exc(), encoding="utf-8")
            sys.exit(1)
    else:
        import tkinter as tk
        from tkinter import messagebox
        window = tk.Tk()
        window.withdraw()
        try:
            if len(sys.argv) == 3 and sys.argv[1] == "--background":
                background(window, site(sys.argv[2]))
            elif getattr(sys, "frozen", False):
                setup(window)
        except Exception as exc:
            messagebox.showerror(TITLE, f"未完成连接，请检查安装权限、旧助手和系统登录项。\n{exc}")
        finally:
            window.destroy()
