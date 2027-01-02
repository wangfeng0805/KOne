"""Authenticated, outbound LAN channel. HTTP pages never call a loopback service."""
import hmac
import ipaddress
import json
from pathlib import Path
import re
import secrets
import socket
import sys
import tempfile
from urllib.parse import urlsplit

from nacl.exceptions import CryptoError
from nacl.public import Box, PrivateKey, PublicKey

if __package__:
    from .workspace_device import Device
else:
    from workspace_device import Device

PATH = "/api/workspace-device/lan/channel"
LIMIT = 1024 * 1024
NETWORKS = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
CONFIG = Path.home() / ".kasi-workspace" / "lan.json"


def lan_site(value):
    if not re.fullmatch(r"http://[a-z0-9][a-z0-9.-]{0,252}(?::[0-9]{1,5})?", value):
        raise ValueError("请使用公司内网 HTTP 地址")
    url = urlsplit(value)
    host = url.hostname
    if not host or url.port == 0 or host == "localhost" or host.endswith(".localhost"):
        raise ValueError("请使用内网地址，本机地址请直接连接")
    if re.fullmatch("[0-9.]+", host) and not any(ipaddress.ip_address(host) in net for net in NETWORKS):
        raise ValueError("仅支持公司内网地址")
    return value


def invite(text):
    parts = text.strip().split()
    if (len(parts) != 4 or parts[0] != 'KASI1' or not re.fullmatch('[0-9a-f]{64}', parts[2])
            or not re.fullmatch('[0-9a-f]{48}', parts[3])):
        raise ValueError("请先在网页点「复制绑定信息」，再点这里")
    return lan_site(parts[1]), parts[2], parts[3]


class Channel:
    """libsodium authenticated boxes. Both peers contribute a new session challenge."""
    def __init__(self, secret, public, role, session=""):
        self.box = Box(secret, public)
        self.role, self.session = role, session
        self.in_seq = self.out_seq = 0

    def encode(self, payload):
        data = json.dumps([self.role, self.session, self.out_seq, payload], ensure_ascii=False).encode()
        self.out_seq += 1
        return bytes(self.box.encrypt(data))

    def decode(self, frame):
        if not isinstance(frame, bytes) or len(frame) > LIMIT:
            raise ValueError("消息无效")
        try:
            role, session, seq, data = json.loads(self.box.decrypt(frame))
        except (CryptoError, ValueError, TypeError):
            raise ValueError("消息认证失败") from None
        if (role != ('web' if self.role == 'device' else 'device') or session != self.session
                or seq != self.in_seq or not isinstance(data, dict)):
            raise ValueError("连接已变化，请重新连接")
        self.in_seq += 1
        return data


def summary(status):
    # No implicit transfer of filenames, paths, query history, change excerpts or pins.
    roots = [{**row, "name": ("文件" if row["kind"] == "file" else "目录") + " " + row["id"][:6]}
             for row in status["roots"]]
    return dict(roots=roots, count=status["count"], updated_at=status["updated_at"],
                skipped=status["skipped"], parsed=status["parsed"], history=[], last_query="",
                pins=[], related=[], changes=[], changes_key="", change_count=0)


class LanDevice(Device):
    validate_site = staticmethod(lan_site)

    def __init__(self, origin, storage, review, **kwargs):
        super().__init__(origin, storage, **kwargs)
        self.review = review

    def verify(self, ticket, nonce):
        # The sole caller is the sequential, authenticated socket dispatcher.
        return self.actor

    def perform(self, who, action, args, *, continuous=False):
        if set(args) & {"action","nonce","ticket"}:
            raise ValueError("参数无效")
        scope = f"{self.origin} · {who['username']} · {who['name']}"
        labels = {"remove":"移除来源", "clear":"移除全部来源", "forget":"清空查询",
                  "ack":"标记已查阅", "pin":"记住来源", "unpin":"取消记忆", "validate":"确认所选资料用于分析"}
        if action in labels:
            detail = json.dumps(args,ensure_ascii=False)
            if action == "validate":
                detail = "仅这一次允许将网页勾选的片段和问题发送给 AI。请核对所选文件。\n\n" + "\n".join(
                    str(row.get("path", "")) for row in args.get("items", []))
            if not self.review(scope, labels[action] + "\n" + detail):
                raise PermissionError
        self.actor = who
        result = self.execute(dict(action=action, nonce=self.challenge()["nonce"], ticket="channel", **args))
        if action in {"choose","choose_files","validate"}:
            return result
        if action not in {"search","recall","read"}:
            return summary(result)
        if action != "read":
            result["status"] = summary(result["status"])
        rows = [result] if action == "read" else result["results"]
        if rows and not continuous:
            preview = "\n\n".join(f"{row['root']} / {row['path']}\n{row['text']}" for row in rows)
            if not self.review(scope, "以下内容将经工作台转发到 HTTP 网页，局域网内可能被查看。\n" + preview):
                raise PermissionError
        return result


def write_config(config, target=CONFIG):
    target.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        path = Path(tmp)/"device"
        path.touch(mode=0o600)
        path.write_text(json.dumps(config), encoding="utf-8")
        path.replace(target)


def dial(origin):
    from websockets.sync.client import connect
    host = urlsplit(lan_site(origin)).hostname
    addresses = socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_STREAM)
    ip = addresses[0][4][0]
    lan_site("http://"+ip)
    # Use exactly the private address just checked, without an ambient proxy.
    sock = socket.create_connection((ip, urlsplit(origin).port or 80), timeout=8)
    try:
        return connect('ws://'+origin[7:]+PATH, sock=sock, proxy=None, max_size=LIMIT,
                       open_timeout=8, close_timeout=2, compression=None)
    except Exception:
        sock.close()
        raise


def handshake(ws, config, token="", updater=None):
    secret = PrivateKey(bytes.fromhex(config["key"]))
    nonce = secrets.token_hex(24)
    channel = Channel(secret, PublicKey(bytes.fromhex(config["server"])), "device", nonce)
    ws.send(json.dumps({"public":bytes(secret.public_key).hex(),"nonce":nonce}))
    hello = channel.decode(ws.recv(timeout=10))
    channel.session += hello["challenge"]
    ws.send(channel.encode(dict(origin=config["origin"], token=token, device=config.get("device",""), read_modes=True,
                                desktop=updater.snapshot() if updater else None,
                                system="Windows" if sys.platform=="win32" else "Mac")))
    return channel, channel.decode(ws.recv(timeout=10))


def bind(link, confirm):
    origin, server, token = invite(link)
    config = dict(origin=origin, server=server, key=bytes(PrivateKey.generate()).hex())
    with dial(origin) as ws:
        channel, info = handshake(ws, config, token)
        if not info.get("code"):
            raise ValueError("绑定信息已使用或过期，请重新复制")
        grant = info.get("grant", "")
        if grant and not re.fullmatch("[0-9a-f]{64}", grant):
            raise ValueError("无效的设备授权")
        if not confirm(info["username"],info["code"],bool(grant)):
            return None
        if grant:
            config["grant"] = grant
        ws.send(channel.encode({"approve":True}))
        result = channel.decode(ws.recv(timeout=10))
        if not result.get("device"):
            raise ValueError("请重新绑定")
        config.update(device=result["device"], username=info["username"], code=info["code"])
        return config


READ_NOTICE = ("此浏览器将自动检索和读取当前账号在这台电脑上已授权的文件和文件夹，"
               "也包括以后主动添加的来源。资料按项目隔离。匹配内容和原文经服务器返回明文 HTTP 网页。"
               "发送给 AI 仍需另行确认。请只在可信内网和自己的浏览器开启。")


def dispatch_lan(device, command, config, target=CONFIG):
    try:
        # A grant is issued over the authenticated channel, outside file operation arguments.
        if "permission" in command:
            grant = command["permission"]
            if (not re.fullmatch("[0-9a-f]{64}", grant) or command.get("username") != config["username"]
                    or not device.review(f"{device.origin} · {config['username']}", "开启持续授权？\n\n" + READ_NOTICE)):
                raise PermissionError
            # An old process must never overwrite a newer binding.
            if json.loads(target.read_text(encoding="utf-8")).get("device") != config["device"]:
                raise PermissionError
            write_config(dict(config, grant=grant), target)
            config["grant"] = grant
            return {"accepted": True}
        who = command["who"]
        if who["username"] != config["username"]:
            raise PermissionError
        grant = config.get("grant", "")
        continuous = bool(grant) and hmac.compare_digest(grant, command.get("grant", ""))
        data = device.perform(who, command["action"], command["args"], continuous=continuous)
        return {"result":data}
    except PermissionError:
        return {"error":"电脑端未同意本次操作，未返回资料。"}
    except ValueError as exc:
        return {"error":str(exc)[:120]}
    except Exception:
        return {"error":"电脑端处理失败，请检查文件及权限后重试。"}


def process_command(device, command, config, target, updater):
    if "heartbeat" in command:
        return {}
    if updater is None:
        return dispatch_lan(device, command, config, target)
    if "update" in command:
        if command["update"] == "check":
            updater.probe.set()
            return {"accepted": True}
        return {"accepted": updater.start(command["update"])}
    try:
        with updater.operation():
            return dispatch_lan(device, command, config, target)
    except ValueError:
        return {"error":"助手正在更新，请稍后再试。"}


def listen(device, config, stop, target=CONFIG, *, updater=None, ready=None):
    delay = 1
    while not stop.is_set():
        try:
            with dial(config["origin"]) as ws:
                channel, info = handshake(ws, config, updater=updater)
                if info.get("revoked"):
                    return
                if not info.get("online"):
                    raise ValueError("未连接")
                delay = 1
                if ready:
                    ready()
                while not stop.is_set():
                    command = channel.decode(ws.recv(timeout=70))
                    reply = process_command(device, command, config, target, updater)
                    if updater:
                        reply["desktop"] = updater.snapshot()
                    ws.send(channel.encode({"id":command["id"], **reply}))
        except Exception:
            stop.wait(delay)
            delay = min(30, delay*2)
