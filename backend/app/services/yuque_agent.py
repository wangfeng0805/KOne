"""Route sync document reads through a signed-in local workbench, single-process only."""
import asyncio
import base64
import binascii
from pathlib import Path
import os
import re
import stat
import secrets
import threading
import time
from contextvars import ContextVar
from contextlib import contextmanager
from urllib.parse import urlparse

import jwt
from fastapi import Header, WebSocket, WebSocketDisconnect

from ..config import settings
from ..db import SessionLocal
from ..domain.errors import SourceError
from ..models import User
from .uploads import max_upload_bytes, yuque_files

_channels = {}
_lock = threading.Lock()
_requested = ContextVar("reader_id", default="")


async def select_reader(x_kasiqa_reader: str = Header("")):
    token = _requested.set(x_kasiqa_reader)
    try:
        yield
    finally:
        _requested.reset(token)


def reader_id() -> str:
    # A tab identifier only, never the browser's session or authorization token.
    value = _requested.get()
    return value if len(value) <= 128 else "invalid-channel"


def is_requested() -> bool:
    return bool(_requested.get())


@contextmanager
def use_reader(channel: str):
    token = _requested.set(channel)
    try:
        yield
    finally:
        _requested.reset(token)


def find(owner):
    # Never borrow another tab when the client explicitly identifies its channel.
    with _lock:
        rows = [r for key, r in _channels.items() if r.owner == owner and time.time() < r.expires
                and (not _requested.get() or _requested.get() == key)]
    return rows[0] if len(rows) == 1 else None


def connected(owner):
    return find(owner) is not None


class Reader:
    def __init__(self, socket, owner, expires):
        self.socket = socket
        self.owner, self.expires = owner, expires
        self.loop = asyncio.get_running_loop()
        self.pending = {}
        self.transfers = {}
        self.closed = False

    async def request(self, url, file=None):
        if self.closed:
            raise SourceError("语雀助手已断开，请稍后重试")
        if len(self.pending) >= 3:
            raise SourceError("语雀读取繁忙，请稍后重试")
        nonce = secrets.token_hex(16)
        reply = self.loop.create_future()
        self.pending[nonce] = reply
        try:
            limit = await asyncio.to_thread(max_upload_bytes)
            self.transfers[nonce] = {"next": 0, "data": bytearray(), "limit": limit}
            await self.socket.send_json({"id": nonce, "url": url, "file": file, "max_bytes": limit})
            return await asyncio.wait_for(reply, 105)
        finally:
            self.pending.pop(nonce, None)
            self.transfers.pop(nonce, None)


async def connect(socket: WebSocket):
    origin = urlparse(socket.headers.get("origin", ""))
    # Same-origin browser channel; preserve the public Host through a reverse proxy.
    if (origin.scheme not in ("http", "https") or origin.netloc != socket.headers.get("host")
            or origin.path or origin.query or origin.fragment or origin.username):
        await socket.close(code=1008)
        return
    await socket.accept()
    key = secrets.token_urlsafe(24)
    reader = None
    try:
        # Authentication stays on the local application connection, never in the extension.
        auth = await asyncio.wait_for(socket.receive_json(), 5)
        claims = jwt.decode(auth["token"], settings.JWT_SECRET, algorithms=["HS256"],
                            options={"require":["sub", "exp"]})
        with SessionLocal() as db:
            user = db.get(User, int(claims["sub"]))
            from ..ai_platform.registry import visible
            if not user or "kasiqa" not in visible(db,user):
                await socket.close(code=1008)
                return
            reader = Reader(socket, user.username, int(claims["exp"]))
        with _lock:
            _channels[key] = reader
        await socket.send_json({"reader":key})
        while True:
            msg = await asyncio.wait_for(socket.receive_json(), max(0, reader.expires-time.time()))
            reply = reader.pending.get(msg.get("id"))
            if reply and not reply.done():
                if msg.get("type") == "file_chunk":
                    try:
                        chunk = base64.b64decode(msg.get("data", ""), validate=True)
                        transfer = reader.transfers[msg["id"]]
                        if (type(msg.get("seq")) is not int or msg["seq"] != transfer["next"]
                                or not chunk or len(chunk) > 192 * 1024
                                or len(transfer["data"]) + len(chunk) > transfer["limit"]):
                            raise ValueError("invalid chunk")
                        transfer["data"].extend(chunk)
                        transfer["next"] += 1
                        await socket.send_json({"ack":msg["id"],"seq":msg["seq"]})
                    except (ValueError, binascii.Error):
                        reader.transfers.pop(msg["id"], None)
                        reply.set_result({"error":"附件分块无效或超过上传限制"})
                elif msg.get("type") == "file_complete":
                    transfer = reader.transfers.pop(msg["id"], None)
                    if not transfer or msg.get("chunks") != transfer["next"]:
                        reply.set_result({"error":"附件传输不完整"})
                    else:
                        reply.set_result(dict(msg, binary=bytes(transfer["data"])))
                else:
                    reader.transfers.pop(msg.get("id"), None)
                    reply.set_result(msg)
    except WebSocketDisconnect:
        pass
    except (jwt.PyJWTError, KeyError, ValueError, TypeError, AttributeError, TimeoutError):
        await socket.close(code=1008)
    finally:
        with _lock:
            _channels.pop(key, None)
        if reader:
            reader.closed = True
            for future in reader.pending.values():
                if not future.done():
                    future.set_exception(SourceError("工作台连接中断，未保存不完整的语雀正文"))


def _exchange(owner, url, file=None):
    reader = find(owner)
    if not reader:
        raise SourceError("语雀助手未连接，请检查本机 Chrome 中的 KasiQA 登录和扩展状态")
    future = asyncio.run_coroutine_threadsafe(reader.request(url, file), reader.loop)
    try:
        data = future.result(timeout=108)
    except (TimeoutError, OSError, RuntimeError, WebSocketDisconnect):
        future.cancel()
        raise SourceError("语雀读取超时或连接中断，请稍后重试") from None
    if data.get("error"):
        raise SourceError(str(data["error"])[:180])
    return data


def read(owner, url):
    data = _exchange(owner, url)
    path = data.get("path")
    initial = urlparse(url).path.rstrip("/").split("/")
    # Yuque can move a document between books within the same team.
    if (not isinstance(path, str) or not re.fullmatch(r"/[\w-]+/[\w-]+/[\w-]+", path)
            or len(initial) != 4 or path.split("/")[1::2] != initial[1::2]):
        raise SourceError("语雀团队或文档编号不一致，未保存内容")
    files = yuque_files(data.get("files", []), path)
    scan, text, title = data.get("scan"), data.get("text"), data.get("title")
    if (not isinstance(scan, dict)
            or scan.get("complete") is not True or not isinstance(text, str) or (not text.strip() and not files)
            or len(text) > 1_000_000 or not isinstance(title, str) or "\x00" in text + title
            or not all(type(scan.get(k)) is int and 0 <= scan[k] <= 1_000_000
                       for k in ("blocks","cards","images")) or not scan["blocks"]):
        raise SourceError("语雀地址或分段结果不完整，未保存本次读取")
    return {"title":title.strip()[:250] or "语雀文档", "text":text.strip(), "files": files,
            "scan":{k:scan[k] for k in ("complete","blocks","cards","images")}}


# Only the loopback workbench can initiate a download. No browser-wide Downloads
# permission or client-supplied file path is needed. Never reuse an existing file.
_download_lock = threading.Lock()


def _candidate_paths(root, name):
    if not name or name.startswith(".") or re.search(r"[/\\\x00-\x1f]", name):
        raise SourceError("附件名称无效")
    p = root / name
    return [p] + [root / f"{p.stem} ({n}){p.suffix}" for n in range(1, 101)]


def _completed(paths, since, expected, timeout=90):
    limit = max_upload_bytes()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = []
        for path in paths:
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
                    or getattr(info, "st_birthtime", info.st_ctime) < since):
                continue
            found.append((path, info))
        if len(found) > 1:
            raise SourceError("出现多个同名下载，无法确认来源，请手动上传")
        if not found:
            time.sleep(.4)
            continue
        path, info = found[0]
        if info.st_size > limit:
            raise SourceError("语雀文件超过大小限制，未导入")
        if not info.st_size or time.time() - info.st_mtime < .5:
            time.sleep(.3)
            continue
        if expected and not (expected * .98 <= info.st_size <= expected * 1.12):
            raise SourceError("实际大小与清单不符，未导入")
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            current = os.fstat(stream.fileno())
            if (not os.path.samestat(info, current) or current.st_nlink != 1
                    or current.st_size != info.st_size):
                raise SourceError("下载文件已变化，请重新确认")
            data = stream.read(info.st_size + 1)
            if len(data) != info.st_size:
                raise SourceError("下载尚未完成，请重试")
            return data
    raise SourceError("未在本机下载目录找到本次文件，请检查 Chrome 下载设置或手动上传")


def download(owner, url, item):
    selected = {k:item[k] for k in ("path","index","name","size")}
    result = _exchange(owner, url, selected)
    if any(result.get(k) != item[k] for k in ("path","name","size")):
        raise SourceError("语雀附件与确认清单不一致")
    data = result.get("binary")
    if data is None:
        try:
            data = base64.b64decode(result.get("data", ""), validate=True)
        except (ValueError, binascii.Error):
            raise SourceError("附件编码无效") from None
    expected = item.get("bytes")
    if (not isinstance(data, bytes) or not data or len(data) > max_upload_bytes()
            or (expected and not expected * .98 <= len(data) <= expected * 1.12)):
        raise SourceError("附件为空、大小已变化或超过上传限制")
    return data


def _legacy_local_download(owner, url, item):
    with _download_lock:
        root = Path.home() / "Downloads"
        if not root.is_dir() or root.is_symlink():
            raise SourceError("本机下载目录不可用，请手动上传")
        paths = [p for p in _candidate_paths(root, item["name"])
                 if not os.path.lexists(p) and not os.path.lexists(str(p) + ".crdownload")]
        if not paths:
            raise SourceError("同名文件过多，请手动上传")
        selected = {k: item[k] for k in ("path", "index", "name", "size")}
        since = time.time()
        result = _exchange(owner, url, selected)
        if result.get("started") is not True or any(result.get(k) != item[k] for k in ("path","name","size")):
            raise SourceError("语雀附件未能启动下载，请重新核对清单")
        return _completed(paths, since, item.get("bytes"))
