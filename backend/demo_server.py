"""Launch a disposable KOne instance on its own origin. Never import a configured server."""
import argparse
import errno
import html
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import sys


def offline(event, args):
    # Includes downloads from URLs typed by a presenter. Incoming HTTP is unaffected.
    if event == "socket.connect" and args[0].family in (socket.AF_INET, socket.AF_INET6):
        raise PermissionError("演示站不连接外部服务")


def stop_session(signum, frame):
    # Uvicorn replays the signal after draining requests. SIGTERM and closing a
    # terminal would otherwise bypass the context manager and leave credentials on disk.
    raise SystemExit(0)


def presenter_page(path, port, roles, passwords):
    """Only the host's private session directory contains the passwords, never the web root."""
    rows = "".join(f"<tr><th>{html.escape(label)}</th><td>{name}</td>"
                   f"<td><code>{html.escape(passwords[name])}</code></td></tr>"
                   for name, (label, _) in roles.items())
    path.write_text(f"""<!doctype html><html lang="zh-CN"><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>KASI ONE 演示账号 · 主持人专用</title>
<style>body{{max-width:750px;margin:5vh auto;padding:22px;font:16px/1.7 system-ui;color:#193151;background:#f4f7fc}}
table{{background:white;border-collapse:collapse;width:100%;border-radius:12px}}td,th{{padding:12px;text-align:left;border-bottom:1px solid #dfE6f1}}
a{{display:inline-block;background:#2356dc;border-radius:8px;color:white;padding:9px 18px;text-decoration:none}}code{{user-select:all}}
section{{overflow:auto}}.k{{color:#3156b8;font-weight:650}}</style>
<p class="k">KASI ONE　 /　仅供演示主持人查看</p><h1>从一个版本看团队如何协作</h1>
<p>在本机打开演示站。其他同事可用这台电脑的局域网地址和端口 {port} 访问。建议只给每人分发对应角色的演示口令，避免共享管理员账号。请勿使用真实资料。</p>
<p><a href="http://127.0.0.1:{port}/" target="_blank" rel="noreferrer">打开演示站　↗</a></p>
<section><table><tr><th>演示身份</th><th>账号</th><th>临时口令（点选后复制）</th></tr>{rows}</table></section>
<h3>建议演示顺序</h3><ol><li>产品查看选座锁座规则和 PRD，追问「查研发进度」。</li>
<li>研发查看未完成任务。测试核对「我的 Bug」，打开用例库、测试计划和用例评审。</li>
<li>PMO 查看「近一周发版风险」与「研发决策驾驶舱」，追溯阻塞项。</li>
<li>管理员查看 AI 调用统计、用户与角色、意见管理。模型数据均为模拟。</li></ol>
<p>要换角色，请退出后重新登录，或用独立浏览器。要清空本场，请用演示管理员打开顶栏「演示」→「一键删除演示数据」并确认。演示站关闭时账号、演示文件和本页都将失效。已另存的副本请自行清除。</p></html>""", encoding="utf-8")
    path.chmod(0o600)


def main():
    parser = argparse.ArgumentParser(description="KASI ONE 独立演示站")
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--lan", action="store_true", help="允许局域网连接")
    parser.add_argument("--open", action="store_true", help="在 Mac 上打开主持人账号页")
    args = parser.parse_args()
    if args.port == 8000:
        parser.error("请为演示站使用独立端口，勿使用工作台的 8000 端口")
    os.environ["KONE_DEMO"] = "1"
    os.umask(0o077)
    from app.config import demo_dir
    if demo_dir is None:
        raise RuntimeError("演示环境未隔离，已中止启动")
    with demo_dir, socket.socket() as sock:
        signal.signal(signal.SIGTERM, stop_session)
        if hasattr(signal, "SIGHUP"):
            signal.signal(signal.SIGHUP, stop_session)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("0.0.0.0" if args.lan else "127.0.0.1", args.port))
        except OSError as exc:
            if exc.errno == errno.EADDRINUSE:
                parser.error(f"端口 {args.port} 已占用。如正在演示，请继续使用本场，或结束本场后再启动。")
            raise
        port = sock.getsockname()[1]
        sys.addaudithook(offline)
        import uvicorn
        from fastapi import Depends, HTTPException
        from fastapi.responses import JSONResponse
        from app.main import app
        from app.db import Base, SessionLocal, engine
        from app.demo import ROLES, populate
        from app.services.auth import require_admin
        from app.config import settings

        passwords = {name: secrets.token_urlsafe(10) for name in ROLES}
        passwords["admin"] = settings.ADMIN_PASSWORD
        app.state.demo_id = secrets.token_hex(16)

        async def isolated_app(scope, receive, send):
            # Chrome and the extension run in other processes, outside the socket hook.
            path = scope.get("path", "").rstrip("/")
            if scope["type"] == "websocket" and path == "/api/integrations/yuque/reader":
                await send({"type": "websocket.close", "code": 1008})
                return
            if scope["type"] == "http" and (
                path == "/api/integrations/yuque/login" or
                (scope["method"] == "PUT" and path == "/api/platform/models")
            ):
                error = JSONResponse({"detail": "演示站不登录语雀、不保存模型密钥或修改模型配置"}, status_code=403)
                await error(scope, receive, send)
                return
            await app(scope, receive, send)

        server = uvicorn.Server(uvicorn.Config(isolated_app, access_log=False, proxy_headers=False, log_level="warning"))

        @app.post("/api/demo/cleanup")
        def close_demo(body: dict, _=Depends(require_admin)):
            if body.get("confirmed") is not True or body.get("instance") != app.state.demo_id:
                raise HTTPException(409, "请核对当前演示批次，刷新后再确认")
            # No caller-provided paths or table names. Uvicorn drains in-flight requests
            # before the TemporaryDirectory context removes this process's owned files.
            server.should_exit = True
            return {"closing": True}

        try:
            Base.metadata.create_all(engine)
            with SessionLocal.begin() as db:
                populate(db, passwords)
            sheet = Path(demo_dir.name) / "演示账号.html"
            presenter_page(sheet, port, ROLES, passwords)
            print(json.dumps({"port": port, "guide": str(sheet)}, ensure_ascii=False), flush=True)
            if args.open:
                subprocess.Popen(["open", str(sheet)])
            server.run(sockets=[sock])
            if not server.started:
                raise RuntimeError("演示站启动失败")
        finally:
            engine.dispose()


if __name__ == "__main__":
    main()
