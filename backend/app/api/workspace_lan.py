"""Account-bound, outbound desktop sessions for the single-worker KASI service."""
import asyncio
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets
import time
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from nacl.public import PrivateKey, PublicKey
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, Session, mapped_column

from runner.workspace_update import version as parse_version, SYSTEMS
from runner.workspace_lan import Channel, lan_site
from ..config import settings
from ..db import Base, SessionLocal, get_db
from ..models import User
from ..services.auth import current_user
from ..services.knowledge_acl import protect_session
from ..services.product_workspace import authorize
from .workspace_device import _personal, _scope

router = APIRouter(prefix="/api/workspace-device/lan", tags=["内网设备"])
INVITES = {}
LIVE = {}
TTL = 300


class Binding(Base):
    __tablename__ = "workspace_devices"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    owner: Mapped[int] = mapped_column(ForeignKey('users.id',ondelete='CASCADE'),index=True)
    username: Mapped[str] = mapped_column(String(64))
    origin: Mapped[str] = mapped_column(String(270))
    public: Mapped[str] = mapped_column(String(64), unique=True)
    system: Mapped[str] = mapped_column(String(12))
    name: Mapped[str] = mapped_column(String(60))
    code: Mapped[str] = mapped_column(String(6))
    created: Mapped[int]
    seen: Mapped[int] = mapped_column(default=0)


class ReadGrant(Base):
    """Existing devices have no row and therefore always require desktop review."""
    __tablename__ = "workspace_read_grants"
    device: Mapped[str] = mapped_column(ForeignKey("workspace_devices.id", ondelete="CASCADE"), primary_key=True)
    browser: Mapped[str] = mapped_column(String(64))
    proof: Mapped[str] = mapped_column(String(64))


class ReadMode(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["ask", "continuous"]


def browser_id(request):
    raw = request.headers.get("x-kasi-browser", "")
    return hashlib.sha256(raw.encode()).hexdigest() if re.fullmatch("[0-9a-f]{64}", raw) else ""


def require_browser(request):
    browser = browser_id(request)
    if not browser:
        raise HTTPException(400, "请允许此浏览器保存本站数据，或选择每次确认。")
    return browser


def trusted(grant, request, link):
    # A login or device ID alone is never a read grant. If network paths differ,
    # require native review even when the browser presents a valid credential.
    return bool(grant and hmac.compare_digest(grant.browser, browser_id(request))
                and (not link or (link.modes and link.ws.client.host == request.client.host)))


class DeviceEvent(Base):
    __tablename__ = "workspace_device_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    device: Mapped[str] = mapped_column(String(32),index=True)
    actor: Mapped[int]
    action: Mapped[str] = mapped_column(String(32))
    at: Mapped[int]


def event(db, device, uid, action):
    db.add(DeviceEvent(device=device,actor=uid,action=action,at=int(time.time())))


def server_key():
    path = Path(settings.DATA_DIR)/"workspace-lan.key"
    if not path.exists():
        path.parent.mkdir(parents=True,exist_ok=True)
        with path.open("xb") as stream:
            path.chmod(0o600)
            stream.write(bytes(PrivateKey.generate()))
    return PrivateKey(path.read_bytes())


def origin_of(request):
    origin = "http://"+request.headers["host"].lower()
    if request.headers.get("origin",origin) != origin:
        raise HTTPException(403,"站点不匹配")
    try:
        return lan_site(origin)
    except ValueError:
        raise HTTPException(400,"请在公司内网站点绑定设备") from None


@router.post("/invite")
async def invite(request:Request, response:Response, body:ReadMode | None=None,
                 user:User=Depends(current_user)):
    origin = origin_of(request)
    browser = require_browser(request) if body and body.mode == "continuous" else ""
    now = time.monotonic()
    for key,(uid,_,until,_) in list(INVITES.items()):
        if until <= now or uid == user.id:
            del INVITES[key]
    token = secrets.token_hex(24)
    INVITES[token] = (user.id,origin,now+TTL,browser)
    response.headers["Cache-Control"]="no-store"
    return {"link":f"KASI1 {origin} {bytes(server_key().public_key).hex()} {token}", "ttl":TTL}


def require_device(db, user, device, admin=False):
    row = db.get(Binding,device)
    if not row or (row.owner != user.id and not (admin and user.role=="admin")):
        raise HTTPException(404,"设备不存在或已解绑")
    return row


@router.get("/devices")
async def devices(request:Request, response:Response, all_devices:bool=False, user:User=Depends(current_user),
                  db:Session=Depends(get_db)):
    if all_devices and user.role!="admin":
        raise HTTPException(403,"仅管理员可查看全员设备")
    response.headers["Cache-Control"]="no-store"
    rows = db.query(Binding, ReadGrant).outerjoin(ReadGrant, ReadGrant.device == Binding.id)
    if not all_devices:
        rows = rows.filter(Binding.owner == user.id)
    result = []
    for row, grant in rows.order_by(Binding.created.desc()):
        if row.code and time.time() - row.created >= TTL:
            continue
        link = LIVE.get(row.id)
        mine = row.owner == user.id
        result.append(dict(id=row.id, name=row.name, username=row.username, system=row.system,
                           origin=row.origin, mine=mine, code=row.code if mine else "",
                           mode="continuous" if grant else "ask",
                           trusted=mine and trusted(grant, request, link),
                           desktop=link.desktop if mine and link else None,
                           supports_modes=bool(link and link.modes),
                           state="pending" if row.code else "active", online=bool(link), seen=row.seen))
    return result


class Approval(BaseModel):
    code:str=Field(pattern=r"^[0-9]{6}$")


class Rename(BaseModel):
    name:str=Field(min_length=1,max_length=60)


@router.post("/devices/{device}/approve")
async def approve(device:str, body:Approval, request:Request, user:User=Depends(current_user),
                  db:Session=Depends(get_db)):
    row=require_device(db,user,device)
    if (row.origin!=origin_of(request) or time.time()-row.created>=TTL or not row.code
            or not hmac.compare_digest(body.code,row.code)):
        raise HTTPException(409,"配对码无效、已过期或已使用")
    grant = db.get(ReadGrant, device)
    if grant and not trusted(grant, request, None):
        raise HTTPException(403, "请回到生成绑定信息的浏览器确认。")
    row.code=""
    event(db,device,user.id,"bind")
    if grant:
        event(db,device,user.id,"continuous")
    db.commit()
    return {"id":device}


@router.post("/devices/{device}/mode")
async def change_mode(device: str, body: ReadMode, request: Request, user: User = Depends(current_user),
                      db: Session = Depends(get_db)):
    row = require_device(db, user, device)
    origin = origin_of(request)
    if row.origin != origin or row.code:
        raise HTTPException(409, "请在原站点完成绑定后设置授权模式。")
    existing = db.get(ReadGrant, device)
    link = LIVE.get(device)
    if body.mode == "ask":
        # Revocation is effective even offline, and cancels a concurrent upgrade.
        if link:
            link.proposal = None
        if existing:
            db.delete(existing)
            event(db, device, user.id, "ask")
            db.commit()
        return {"mode": "ask"}
    browser = require_browser(request)
    if existing:
        raise HTTPException(409, "已开启持续授权。更换浏览器前请先切换为每次确认。")
    if not link:
        raise HTTPException(409, "请先启动此电脑上的助手。")
    if not link.modes:
        raise HTTPException(409, "请先退出旧助手，再打开新版安装包并选择「更新并保留内网绑定」。")
    if link.ws.client.host != request.client.host:
        raise HTTPException(409, "请在运行助手的电脑上使用同一网络开启持续授权。")
    if link.busy.locked():
        raise HTTPException(409, "设备正在处理其他操作，请稍后再试。")
    uid, username = user.id, user.username
    db.close()
    proof = secrets.token_hex(32)
    link.proposal = proof
    try:
        reply = await link.exchange(dict(permission=proof, username=username), 110)
        if LIVE.get(device) is not link or link.proposal != proof:
            raise HTTPException(409, "授权状态已变化，请重新检查。")
        if not reply or reply.get("accepted") is not True:
            raise HTTPException(409, "电脑端未确认，仍需每次确认。")
        with SessionLocal() as fresh:
            actor = fresh.get(User, uid)
            if not actor or actor.username != username:
                raise HTTPException(403, "账号已变更。")
            row = require_device(fresh, actor, device)
            if row.origin != origin or row.code or fresh.get(ReadGrant, device):
                raise HTTPException(409, "绑定信息已变化，请刷新后重试。")
            fresh.add(ReadGrant(device=device, browser=browser, proof=proof))
            event(fresh, device, uid, "continuous")
            fresh.commit()
        return {"mode": "continuous"}
    finally:
        if link.proposal == proof:
            link.proposal = None


@router.patch("/devices/{device}")
async def rename(device:str, body:Rename, user:User=Depends(current_user),db:Session=Depends(get_db)):
    row=require_device(db,user,device)
    if not body.name.strip():
        raise HTTPException(422,"请填写设备名称")
    row.name=body.name.strip()
    event(db,device,user.id,"rename")
    db.commit()
    return {"name":row.name}


@router.delete("/devices/{device}")
async def revoke(device:str,user:User=Depends(current_user),db:Session=Depends(get_db)):
    row=require_device(db,user,device,admin=True)
    db.query(ReadGrant).filter_by(device=device).delete()
    db.delete(row)
    event(db,device,user.id,"revoke")
    db.commit()
    connection=LIVE.pop(device,None)
    if connection:
        await connection.close()
    return {"removed":True}


def desktop_info(data):
    if not isinstance(data, dict):
        return None
    try:
        version, latest = data["version"], data["latest"]
        current = parse_version(version)
        if latest != "" and parse_version(latest) <= current:
            return None
        if data["platform"] not in SYSTEMS or data["state"] not in (
                "checking", "available", "current", "unavailable", "failed", "downloading", "restarting"):
            return None
        return dict(version=version, latest=latest, platform=data["platform"], state=data["state"])
    except (KeyError, ValueError):
        return None


class UpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str = Field(pattern=r"^(check|[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6})$")


@router.post("/devices/{device}/update")
async def update_device(device: str, body: UpdateRequest, request: Request,
                        user: User = Depends(current_user), db: Session = Depends(get_db)):
    row = require_device(db, user, device)
    link = LIVE.get(device)
    if row.origin != origin_of(request) or row.code or not link or not link.desktop:
        raise HTTPException(409, "请连接支持一键更新的助手后重试。")
    if link.ws.client.host != request.client.host:
        raise HTTPException(409, "请在助手所在电脑上使用同一网络更新。")
    status = link.desktop
    if status["state"] in ("downloading", "restarting") or (
            body.version != "check" and (status["state"] not in ("available", "failed")
                                         or body.version != status["latest"])):
        raise HTTPException(409, "更新状态已变化，请重新检查。")
    uid = user.id
    db.close()
    reply = await link.exchange({"update": body.version}, 10)
    if LIVE.get(device) is not link or not reply or reply.get("accepted") is not True:
        raise HTTPException(409, "助手忙碌或连接已变化，请稍后重试。")
    if body.version != "check":
        event(db, device, uid, "update:" + body.version)
        db.commit()
    return {"accepted": True}


class Link:
    def __init__(self, ws, channel, modes, desktop=None):
        self.desktop = desktop_info(desktop)
        self.modes = modes
        self.proposal = None
        self.ws, self.channel = ws, channel
        self.busy = asyncio.Lock()
        self.waiter = None
        self.request_id = None

    def abort(self):
        if self.waiter and not self.waiter.done():
            self.waiter.set_result(None)

    async def close(self):
        self.abort()
        try:
            await self.ws.close()
        except (RuntimeError, OSError):
            pass

    async def exchange(self, payload, timeout):
        if self.busy.locked():
            raise HTTPException(409,"助手正在等待电脑端操作，请稍后重试")
        async with self.busy:
            self.waiter=asyncio.get_running_loop().create_future()
            self.request_id=secrets.token_hex(16)
            try:
                await self.ws.send_bytes(self.channel.encode(dict(id=self.request_id,**payload)))
                return await asyncio.wait_for(self.waiter,timeout)
            except (RuntimeError,OSError,asyncio.TimeoutError,WebSocketDisconnect):
                await self.close()
                return None
            finally:
                self.waiter=None

    async def heartbeat(self):
        while True:
            await asyncio.sleep(15)
            if not self.busy.locked() and not await self.exchange({"heartbeat":True},10):
                return

    async def receive(self):
        beat=asyncio.create_task(self.heartbeat())
        try:
            while True:
                reply=self.channel.decode(await self.ws.receive_bytes())
                if not self.waiter or self.waiter.done() or reply.get("id")!=self.request_id:
                    raise ValueError("操作不匹配")
                if "desktop" in reply:
                    self.desktop = desktop_info(reply["desktop"])
                self.waiter.set_result(reply)
        finally:
            beat.cancel()
            await asyncio.gather(beat,return_exceptions=True)
            self.abort()


async def enroll(ws, channel, body, origin, public):
    token=body["token"]
    entry=INVITES.pop(token,None)
    system=body.get("system")
    if not entry or entry[1]!=origin or entry[2]<=time.monotonic() or system not in ("Mac","Windows"):
        await ws.send_bytes(channel.encode({"expired":True}))
        return
    uid, browser = entry[0], entry[3]
    if browser and body.get("read_modes") is not True:
        await ws.send_bytes(channel.encode({"upgrade": True}))
        return
    proof = secrets.token_hex(32) if browser else ""
    code=f"{secrets.randbelow(1000000):06d}"
    with SessionLocal() as db:
        user=db.get(User,uid)
        if not user:
            return
        username=user.username
    await ws.send_bytes(channel.encode({"username":username,"code":code,"grant":proof}))
    confirmation=channel.decode(await asyncio.wait_for(ws.receive_bytes(),120))
    if confirmation!={"approve":True} or time.monotonic()>=entry[2]:
        return
    device=secrets.token_hex(16)
    with SessionLocal() as db:
        db.query(Binding).filter(Binding.code!="", Binding.created < time.time()-TTL).delete()
        if db.query(Binding).filter_by(public=public).first() or not db.get(User,uid):
            return
        db.add(Binding(id=device,owner=uid,username=username,origin=origin,public=public,system=system,
                       name=f"{system} · {device[:6]}",code=code,created=int(time.time())))
        if proof:
            db.flush()
            db.add(ReadGrant(device=device, browser=browser, proof=proof))
        event(db,device,uid,"pair")
        db.commit()
    await ws.send_bytes(channel.encode({"device":device}))


@router.websocket("/channel")
async def connect(ws:WebSocket):
    # Native client only. No browser cookies, no credentials in URLs.
    if "origin" in ws.headers:
        await ws.close()
        return
    await ws.accept()
    link=None
    try:
        origin=origin_of(ws)
        hello=await asyncio.wait_for(ws.receive_text(),8)
        if len(hello)>256:
            return
        hello=json.loads(hello)
        public,nonce=hello["public"],hello["nonce"]
        if not re.fullmatch("[a-f0-9]{64}",public) or not re.fullmatch("[a-f0-9]{48}",nonce):
            return
        channel=Channel(server_key(),PublicKey(bytes.fromhex(public)),"web",nonce)
        challenge=secrets.token_hex(24)
        await ws.send_bytes(channel.encode({"challenge":challenge}))
        channel.session+=challenge
        body=channel.decode(await asyncio.wait_for(ws.receive_bytes(),10))
        if body.get("origin")!=origin:
            return
        if body.get("token"):
            await enroll(ws,channel,body,origin,public)
            return
        device=body["device"]
        if not re.fullmatch("[a-f0-9]{32}",device):
            return
        with SessionLocal() as db:
            row=db.get(Binding,device)
            valid=row and row.public==public and row.origin==origin
            waiting=valid and row.code and time.time()-row.created<TTL
            if valid and not row.code:
                row.seen=int(time.time())
                event(db,device,row.owner,"connect")
                db.commit()
        if not valid or row.code:
            await ws.send_bytes(channel.encode({"revoked":not bool(waiting)}))
            return
        previous=LIVE.get(device)
        link=Link(ws,channel,body.get("read_modes") is True,body.get("desktop"))
        LIVE[device]=link
        if previous:
            await previous.close()
        await ws.send_bytes(channel.encode({"online":True}))
        await link.receive()
    except (WebSocketDisconnect,asyncio.TimeoutError,OSError,ValueError,KeyError,
            RuntimeError,TypeError,HTTPException):
        pass
    finally:
        if link and LIVE.get(device) is link:
            LIVE.pop(device)
            with SessionLocal() as db:
                row=db.get(Binding,device)
                if row:
                    row.seen=int(time.time())
                    db.commit()
        try:
            await ws.close()
        except (WebSocketDisconnect,RuntimeError,OSError):
            pass


class Command(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    device:str=Field(pattern=r"^[a-f0-9]{32}$")
    folder_id:int=Field(default=0, ge=0,lt=2**31)
    project_id:int=Field(default=0, ge=0,lt=2**31)
    library_id:int=Field(gt=0,lt=2**31)
    action:Literal["scan","choose","choose_files","add","remove","clear","pin","unpin","search",
                   "recall","read","validate","ack","forget"]
    args:dict=Field(default_factory=dict)


def identity(db,user,body,origin):
    row=require_device(db,user,body.device)
    if row.origin!=origin or row.code:
        raise HTTPException(409,"请先在本站完成设备绑定")
    if bool(body.folder_id)==bool(body.project_id):
        raise HTTPException(422,"请选择一个项目")
    if body.folder_id:
        scope,name=_personal(db,user,body.folder_id,body.library_id)
    else:
        project,library=authorize(db,user,body.project_id,body.library_id)
        scope,name=_scope(user,project,library),project["product"]
    return dict(scope=hashlib.sha256((row.id+scope).encode()).hexdigest(),username=user.username,name=name)


@router.post("/execute")
async def execute(request:Request,response:Response,body:Command,user:User=Depends(current_user),
                  db:Session=Depends(get_db)):
    origin=origin_of(request)
    if len(json.dumps(body.args))>32768 or {"nonce","action","ticket","permission","grant"} & body.args.keys():
        raise HTTPException(422,"参数无效")
    who=identity(db,user,body,origin)
    link=LIVE.get(body.device)
    if not link:
        raise HTTPException(409,"设备离线，请打开这台电脑上的助手")
    grant = db.get(ReadGrant, body.device)
    proof = grant.proof if body.action in ("search", "recall", "read") and trusted(grant, request, link) else ""
    uid=user.id
    db.close()  # Never keep a DB connection while the user reviews a native dialog.
    reply=await link.exchange(dict(action=body.action,args=body.args,who=who,grant=proof),195)
    with SessionLocal() as fresh:
        actor=fresh.get(User,uid)
        if not actor:
            raise HTTPException(403,"账号已失效")
        protect_session(fresh,actor)
        if identity(fresh,actor,body,origin)!=who:
            raise HTTPException(403,"权限已变更")
        if not reply or LIVE.get(body.device) is not link:
            raise HTTPException(409,"设备已断开，请重新连接")
        if proof:
            latest = fresh.get(ReadGrant, body.device)
            if not trusted(latest, request, link) or not hmac.compare_digest(latest.proof, proof):
                raise HTTPException(409, "持续授权已取消，本次资料未返回。")
        if body.action!="scan":
            event(fresh,body.device,uid,("denied:" if "error" in reply else "")+body.action)
            fresh.commit()
    if "error" in reply:
        raise HTTPException(400,str(reply["error"])[:120])
    response.headers["Cache-Control"]="private, no-store"
    return reply["result"]
