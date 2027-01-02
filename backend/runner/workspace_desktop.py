"""Per-user graphical installer and login helper. No browser session is stored here."""
from contextlib import nullcontext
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
    from . import workspace_update as updates
    from . import workspace_lan as lan
    from .workspace_device import Device, Handler, PORT, ThreadingHTTPServer, site
else:
    import workspace_update as updates
    import workspace_lan as lan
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


def startup_mode(origin):
    return "lan" if origin == "lan" else site(origin)


def windows_command(target, origin):
    return f'"{target}" --background {startup_mode(origin)}'


def launch_agent(target, origin):
    return plistlib.dumps(dict(Label=LABEL, RunAtLoad=True,
                                ProgramArguments=[str(target), "--background", startup_mode(origin)]))


def install(origin):
    """Copy out of Downloads/the mounted image before registering at login."""
    origin = startup_mode(origin)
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


def background(root, origin, receipt=None):
    import tkinter as tk
    from tkinter import filedialog, ttk
    config = json.loads(lan.CONFIG.read_text(encoding="utf-8")) if origin == "lan" else {}
    endpoint = lan.lan_site(config["origin"]) if origin == "lan" else origin
    offered = set()
    connected = threading.Event()

    def ready():
        if connected.is_set():
            return
        if receipt:
            if (receipt/"cancel").exists():
                return
            (receipt/"ready").touch()
        connected.set()
        threading.Thread(target=updates.cleanup, daemon=True).start()
        threading.Thread(target=updater.poll, daemon=True).start()

    def check_cancel():
        if (receipt/"cancel").exists():
            root.quit()
        elif not connected.is_set():
            root.after(300, check_cancel)

    prompts = {}

    def notify(state, label):
        def show():
            old = prompts.pop(label, None)
            if old and old.winfo_exists():
                old.destroy()
            if state == "restarting":
                root.quit()
                return
            if state == "available" and (label in offered or updater.snapshot()["state"] != state):
                return
            offered.add(label)
            panel = prompts[label] = tk.Toplevel(root)
            panel.title(TITLE)
            text = tk.StringVar(value=(
                "下载、校验或自检失败，原版仍在运行。请稍后重试。" if state == "failed"
                else f"发现新版 {label}，当前版本 {updates.VERSION}。\n更新后自动重启并保留设备绑定和资料授权。"))
            ttk.Label(panel, textvariable=text, wraplength=380).pack(padx=20, pady=15)
            def accept():
                if updater.start(label):
                    text.set("正在下载并校验，随后会自动重启。")
                    button.configure(state="disabled")
                else:
                    text.set("助手忙碌或版本已变化，请稍后在工作台检查更新。")
            button = ttk.Button(panel, text="立即更新", command=accept)
            button.pack(side="right", padx=15, pady=12)
            ttk.Button(panel, text="稍后", command=panel.destroy).pack(side="right", pady=12)
            panel.lift()
        root.after(0, show)

    updater = updates.Updater(endpoint, origin, notify)
    if receipt:
        root.after(300, check_cancel)

    def release():
        # Release the updater only after the GUI is no longer accepting operations.
        if updater.work:
            (updater.work/"release").touch()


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

    if origin == "lan":
        from tkinter import ttk
        from tkinter.scrolledtext import ScrolledText
        def review(scope, preview):
            answer = queue.Queue(1)
            def show():
                import tkinter as tk
                panel = tk.Toplevel(root)
                panel.title("KASI ONE · 内网操作确认")
                panel.attributes("-topmost", True)
                ttk.Label(panel, text=scope, wraplength=590, padding=14).pack(anchor="w")
                text = ScrolledText(panel, width=74, height=20, wrap="word")
                text.insert("1.0",preview)
                text.configure(state="disabled")
                text.pack(padx=14)
                def finish(allow):
                    if answer.empty():
                        answer.put_nowait(allow)
                    panel.destroy()
                panel.protocol("WM_DELETE_WINDOW", lambda:finish(False))
                panel.bind("<Escape>",lambda _:finish(False))
                panel.after(90000,lambda:finish(False))
                allow_text = "开启持续授权" if preview.startswith("开启持续授权？") else "仅本次允许"
                ttk.Button(panel,text=allow_text,command=lambda:finish(True)).pack(side="right",padx=12,pady=12)
                ttk.Button(panel,text="拒绝",command=lambda:finish(False)).pack(side="right")
                panel.lift()
            root.after(0,show)
            return answer.get(timeout=100)
        device = lan.LanDevice(config["origin"], lan.CONFIG.parent, review,
                               picker=lambda title:pick(title,False),file_picker=lambda title:pick(title,True))
        stop = threading.Event()
        def run():
            lan.listen(device, config, stop, updater=updater, ready=ready)
            root.after(0,root.quit)
        threading.Thread(target=run,daemon=True).start()
        root.mainloop()
        stop.set()
        release()
        return

    with ThreadingHTTPServer(("127.0.0.1", PORT), Handler) as server:
        server.device = Device(origin, Path.home()/".kasi-workspace",
                               picker=lambda title: pick(title, False),
                               file_picker=lambda title: pick(title, True))
        server.updater = updater
        threading.Thread(target=server.serve_forever, daemon=True).start()
        root.after(0, ready)
        root.mainloop()
        server.shutdown()
    release()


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
        server = None
    root.title(TITLE)
    root.resizable(False, False)
    root.attributes("-topmost", True)
    frame = ttk.Frame(root, padding=24)
    frame.pack()
    ttk.Label(frame, text="连接 KASI ONE", font=("", 16, "bold")).pack(anchor="w")
    label = ttk.Label(frame, text="请保持网页的「本地资料」或「工作空间」打开。\n等待网页连接，随后请核对站点地址。", padding=(0,16))
    if not server:
        label.config(text="直连助手已运行或端口被占用。更新请先退出旧版。\n使用公司内网时可从剪贴板绑定。")
    label.pack()
    def pair_lan():
        try:
            link = root.clipboard_get()
            origin, _, _ = lan.invite(link)
            def confirm(username,code,continuous):
                notice = "持续授权。"+lan.READ_NOTICE if continuous else "每次确认。返回匹配内容和原文前将在此电脑询问。"
                return messagebox.askyesno(TITLE,
                    f"绑定到 {origin}\n账号：{username}\n配对码：{code}\n\n{notice}\n\n请记住配对码，稍后在网页核对。确认安装并随登录启动？",
                    parent=root,default="no")
            config = lan.bind(link, confirm)
            if config:
                lan.write_config(config)
                approved.append("lan")
                approved.append(config["code"])
                root.quit()
        except ValueError as exc:
            messagebox.showwarning(TITLE,str(exc),parent=root)
        except Exception:
            messagebox.showwarning(TITLE,"请复制新的绑定信息，核对公司网络和站点后重试。",parent=root)
    ttk.Button(frame, text="内网 HTTP · 从剪贴板绑定", command=pair_lan).pack(anchor="w",pady=6)
    if lan.CONFIG.is_file():
        def resume_lan():
            try:
                config = json.loads(lan.CONFIG.read_text(encoding="utf-8"))
                origin = lan.lan_site(config["origin"])
                account = config["username"]
            except (KeyError, OSError, ValueError, TypeError):
                messagebox.showwarning(TITLE,"无法读取原绑定，请从工作台重新绑定。",parent=root)
                return
            if messagebox.askyesno(TITLE, f"更新并连接 {origin} · {account}？\n请先退出旧助手。"
                                  "保留现有设备和资料范围，已解绑的设备请重新绑定。",
                                  parent=root,default="no"):
                approved.append("lan")
                root.quit()
        ttk.Button(frame, text="更新并保留内网绑定", command=resume_lan).pack(anchor="w",pady=6)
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
        if server and not server.proposals.empty():
            origin = server.proposals.get_nowait()
            if origin not in denied:
                if messagebox.askyesno(TITLE, f"请核对浏览器地址，只连接你信任的工作台。\n\n{origin}\n\n确认安装并随当前用户登录启动？\n文件和文件夹需另行选择授权。", parent=root, default="no"):
                    approved.append(origin)
                    root.quit()
                    return
                denied.add(origin)
                label.config(text="已拒绝该站点。等待其他站点，或取消后重新打开安装包。")
        root.after(250, poll)

    with server or nullcontext():
        if server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
        root.after(100, poll)
        root.mainloop()
        if server:
            server.shutdown()
    if not approved:
        return
    origin = approved[0]
    label.config(text="正在安装并连接工作台…")
    cancel.pack_forget()
    root.update()
    child = install(origin)
    if origin == "lan":
        if len(approved) > 1:
            messagebox.showinfo(TITLE,f"请回网页核对配对码 {approved[1]} 并确认绑定。",parent=root)
        else:
            messagebox.showinfo(TITLE,"助手已启动。请到个人设置 → 设备管理查看连接状态和授权模式。",parent=root)
        return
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
    from websockets.sync.client import connect as websocket_connect
    from nacl.public import PrivateKey
    a,b = PrivateKey.generate(),PrivateKey.generate()
    outgoing = lan.Channel(a,b.public_key,'web')
    incoming = lan.Channel(b,a.public_key,'device')
    assert incoming.decode(outgoing.encode({"mode":"lan"})) == {"mode":"lan"}
    root = tkinter.Tk()
    root.withdraw()
    root.update_idletasks()
    root.destroy()
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        target = base / ("test.app" if sys.platform == "darwin" else "test.exe")
        work = base / "work"
        work.mkdir()
        staged = work / target.name
        if sys.platform == "darwin":
            target.mkdir()
            staged.mkdir()
        else:
            target.touch()
            staged.touch()
        assert updates.replace_and_start(target, staged, lambda program, check: program.exists())
        assert (work / ("previous" + target.suffix)).exists()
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
    if sys.argv[1:2] == ["--self-test"]:
        try:
            if len(sys.argv) > 2 and sys.argv[2] != updates.VERSION:
                raise ValueError("更新包版本不一致")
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
            if len(sys.argv) == 3 and sys.argv[1] == "--apply-update" and getattr(sys,"frozen",False):
                result = updates.apply_update(startup_mode(sys.argv[2]))
                if result is False:
                    messagebox.showwarning(TITLE, "新版未能连接，已重新启动原版本。请检查网络后重试。",parent=window)
            elif len(sys.argv) == 5 and sys.argv[1] == "--background" and sys.argv[3] == "--receipt":
                background(window, startup_mode(sys.argv[2]), updates.transaction(sys.argv[4]))
            elif len(sys.argv) == 3 and sys.argv[1] == "--background":
                background(window, startup_mode(sys.argv[2]))
            elif getattr(sys, "frozen", False):
                setup(window)
        except Exception as exc:
            messagebox.showerror(TITLE, f"未完成连接，请检查安装权限、旧助手和系统登录项。\n{exc}")
        finally:
            window.destroy()
