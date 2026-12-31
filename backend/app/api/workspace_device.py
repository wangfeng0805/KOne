"""Short-lived product capabilities. The helper never receives a login token or browser cookie."""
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

from ..config import BACKEND_DIR, settings
from ..db import get_db
from ..models import User
from ..services.auth import current_user
from ..services.knowledge_acl import protect_session
from ..services.product_workspace import authorize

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


class VerifyTicket(Challenge):
    ticket: str = Field(min_length=1, max_length=2048)


def _scope(user, project, library):
    return hashlib.sha256(json.dumps(
        [user.id, user.username, str(user.created_at), project["id"], project["product"], library]
    ).encode()).hexdigest()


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
    project, library = authorize(db, user, claims["pid"], claims["lib"])
    scope = _scope(user, project, library)
    if not hmac.compare_digest(scope, claims["scope"]):
        raise HTTPException(403, "产品或账号已变更")
    return dict(scope=scope, username=user.username, name=project["product"])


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
