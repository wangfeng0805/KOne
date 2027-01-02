"""Short-lived product and personal project capabilities. The helper never receives a login token or browser cookie."""
from functools import lru_cache
import hashlib
import hmac
import io
import json
import secrets
import time
import zipfile

import jwt
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from runner import workspace_update as up
from runner.desktop_release import INSTALLERS
from ..config import BACKEND_DIR, settings
from ..db import get_db
from ..models import User
from ..services.auth import current_user
from ..services.knowledge_acl import protect_session
from ..services.delivery import Project
from ..services.product_workspace import analyze_excerpts, authorize
from .home_context import HomeFolder, NOT_FOUND
from .product_workspace import Analysis

router = APIRouter(prefix="/api/workspace-device", tags=["产品工作空间"])
AUDIENCE = "kasi-workspace-device-v1"
# Domain separation also prevents presenting a local ticket as a KASI session.
KEY = (secrets.token_bytes(32) if settings.JWT_SECRET.startswith("change-me-") else
       hmac.digest(settings.JWT_SECRET.encode(), AUDIENCE.encode(), "sha256"))


class Challenge(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    nonce: str = Field(pattern="^[0-9a-f]{48}$")


class RequestTicket(Challenge):
    project_id: int = Field(gt=0, lt=2**31)
    library_id: int = Field(ge=0, lt=2**31)


class PersonalTicket(Challenge):
    folder_id: int = Field(gt=0, lt=2**31)
    library_id: int = Field(gt=0, lt=2**31)


class VerifyTicket(Challenge):
    ticket: str = Field(min_length=1, max_length=2048)


def _scope(user, project, library):
    return hashlib.sha256(json.dumps(
        [user.id, user.username, str(user.created_at), project["id"], project["product"], library]
    ).encode()).hexdigest()


def _personal(db, user, fid, library):
    # A team link can narrow access but cannot make a personal folder visible to others.
    folder = db.query(HomeFolder).filter_by(id=fid, owner_id=user.id, library_id=library).first()
    if not folder:
        raise HTTPException(404, NOT_FOUND)
    if folder.project_id:
        record = db.get(Project, folder.project_id)
        project = record.data() if record else {}
        roles = project.get("roles", {}).get(str(user.id), [])
        if (not project or project.get("library_id") not in (None, 0, library)
                or (user.role != "admin" and not roles)):
            raise HTTPException(404, NOT_FOUND)
        if "公共账号" in roles or project.get("shared") == user.id:
            raise HTTPException(403, "请使用个人账号连接本地资料")
    # HomeFolder IDs are never reused. A rename keeps the grant, unlike deletion.
    scope = hashlib.sha256(json.dumps([
        "home-folder-v1", user.id, user.username, str(user.created_at), library, fid, folder.project_id
    ]).encode()).hexdigest()
    return scope, folder.name


@router.post("/home-ticket")
def home_ticket(body: PersonalTicket, response: Response, db: Session = Depends(get_db),
                user: User = Depends(current_user)):
    scope, _ = _personal(db, user, body.folder_id, body.library_id)
    response.headers["Cache-Control"] = "private, no-store"
    return {"ticket": jwt.encode(dict(uid=user.id, kind="home", pid=body.folder_id, lib=body.library_id,
                                      scope=scope, nonce=body.nonce, exp=int(time.time())+30, aud=AUDIENCE),
                                 KEY, algorithm="HS256")}


@router.post("/home/{folder_id:int}/ask")
def home_ask(folder_id: int, body: Analysis, response: Response, db: Session = Depends(get_db),
             user: User = Depends(current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    _personal(db, user, folder_id, body.library_id)
    return analyze_excerpts(user, "个人项目", [], body.confirmed, body.allow_cloud,
                            body.question, [row.model_dump() for row in body.excerpts], skill_ids=body.skill_ids)


@router.post("/ticket")
def issue(body: RequestTicket, response: Response, db: Session = Depends(get_db),
          user: User = Depends(current_user)):
    project, library = authorize(db, user, body.project_id, body.library_id)
    response.headers["Cache-Control"] = "private, no-store"
    return {"ticket": jwt.encode(dict(uid=user.id, pid=project["id"], lib=library,
                                      scope=_scope(user, project, library), nonce=body.nonce,
                                      exp=int(time.time())+30, aud=AUDIENCE), KEY, algorithm="HS256")}


@router.post("/verify")
def verify(body: VerifyTicket, response: Response, db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "private, no-store"
    try:
        claims = jwt.decode(body.ticket, KEY, algorithms=["HS256"], audience=AUDIENCE,
                            options={"require":["exp","aud","uid","pid","lib","scope","nonce"]})
    except jwt.PyJWTError:
        raise HTTPException(403, "本机授权凭证无效或已过期") from None
    user = db.get(User, claims["uid"])
    if not user or not hmac.compare_digest(body.nonce, claims["nonce"]):
        raise HTTPException(403, "本机授权无效")
    protect_session(db, user)
    if claims.get("kind") == "home":
        scope, name = _personal(db, user, claims["pid"], claims["lib"])
    else:
        project, library = authorize(db, user, claims["pid"], claims["lib"])
        scope, name = _scope(user, project, library), project["product"]
    if not hmac.compare_digest(scope, claims["scope"]):
        raise HTTPException(403, "产品或账号已变更")
    return dict(scope=scope, username=user.username, name=name)


@router.get("/kasi-workspace.pyz")
def bundle():
    base = BACKEND_DIR / "runner"
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.write(base / "workspace_device.py", "__main__.py")
        archive.write(base / "workspace_index.py", "workspace_index.py")
    return Response(data.getvalue(), media_type="application/octet-stream", headers={
        "Content-Disposition": 'attachment; filename="kasi-workspace.pyz"',
        "Cache-Control": "no-store",
    })


# Published out of band by the release operator. Never serve user-provided paths.
def _installer(platform):
    from pathlib import Path
    if platform in INSTALLERS:
        path = Path(settings.DATA_DIR) / "workspace-installers" / INSTALLERS[platform]
        if not path.is_symlink() and path.is_file() and path.stat().st_size:
            return path
    return None


@router.get("/installers")
def installers(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return [name for name in INSTALLERS if _installer(name)]


@router.get("/installers/{platform}")
def download_installer(platform: str):
    from fastapi.responses import FileResponse
    path = _installer(platform)
    if not path:
        raise HTTPException(404, "该系统的安装包暂未发布，请联系管理员")
    return FileResponse(path, filename=path.name, media_type="application/octet-stream",
                        headers={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff"})


@lru_cache(maxsize=12)
def _digest(path, inode, changed, size):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(262144), b""):
            digest.update(block)
    return digest.hexdigest()


@router.get("/updates/{platform}")
def desktop_release(platform: str):
    package = _installer(platform)
    if package:
        manifest = package.with_name(platform + ".json")
        try:
            if not manifest.is_symlink() and manifest.is_file():
                with manifest.open("rb") as stream:
                    raw = stream.read(4097)
                entry = up.verify(raw, platform, "0.0.0")
                st = package.stat()
                if (entry and st.st_size == entry["size"]
                        and entry["sha256"] == _digest(package, st.st_ino, st.st_ctime_ns, st.st_size)):
                    return Response(raw, media_type="application/json", headers={"Cache-Control": "no-store"})
        except (OSError, ValueError):
            pass
    raise HTTPException(404, "尚无可验证的更新包")
