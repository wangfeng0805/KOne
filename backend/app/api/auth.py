from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..services.audit import record
from ..ai_platform import registry
from ..ai_platform.records import Profile
from sqlalchemy.exc import IntegrityError
from ..db import get_db
from ..models import TransferGrant, User
from ..schemas import LoginIn, UserIn
from ..services.auth import create_token, current_user, hash_password, require_admin, transfer_flags, verify_password

router = APIRouter(prefix="/api", tags=["auth"])


def _user_out(u: User, db=None) -> dict:
    info = {"id": u.id, "username": u.username, "display_name": u.display_name or u.username, "role": u.role}
    if db is not None:
        from ..ai_platform.model_settings import snapshot
        from ..services.workspace_assistant import available, choices
        info.update(default_ai_mode=snapshot().mode, jobs=registry.roles(db,u), agents=registry.visible(db,u))
        info["transfer"] = transfer_flags(u, info["jobs"], db.get(TransferGrant, u.id))
        info["workspace_actions"] = choices(available(u, info["jobs"], info["agents"]))
    return info


@router.post("/auth/login")
def login(body: LoginIn, db: Session = Depends(get_db)):
    user = db.query(User).filter_by(username=body.username).first()
    if not user or not verify_password(body.password, user.password_hash):
        raise HTTPException(401, "用户名或密码错误")
    return {"token": create_token(user), "user": _user_out(user,db)}


@router.get("/auth/me")
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _user_out(user,db)


@router.get("/users")
def list_users(db: Session = Depends(get_db), _: User = Depends(current_user)):
    return [_user_out(u) for u in db.query(User).order_by(User.id)]


@router.post("/users")
def create_user(body: UserIn, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    if db.query(User).filter_by(username=body.username).first():
        raise HTTPException(400, "用户名已存在")
    u = User(username=body.username, display_name=body.display_name, role=body.role,
             password_hash=hash_password(body.password))
    db.add(u)
    try:
        db.flush()
        db.add(Profile(user_id=u.id,jobs=body.jobs))
        record(db, user.username, "创建用户", body.username, ", ".join(body.jobs))
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409,"用户名已存在") from None
    return _user_out(u,db)


from pydantic import BaseModel, Field
from ..models import SystemParameter
from ..services.uploads import max_upload_mb


class SystemParametersIn(BaseModel):
    max_upload_mb: int = Field(strict=True, ge=1, le=1024)


@router.get("/system-parameters")
def get_system_parameters(user: User = Depends(require_admin)):
    return {"max_upload_mb": max_upload_mb()}


@router.put("/system-parameters")
def save_system_parameters(body: SystemParametersIn, db: Session = Depends(get_db),
                           user: User = Depends(require_admin)):
    row = db.get(SystemParameter, "max_upload_mb")
    if row is None:
        row = SystemParameter(key="max_upload_mb", value=body.max_upload_mb)
        db.add(row)
    else:
        row.value = body.max_upload_mb
    record(db, user.username, "修改系统参数", "max_upload_mb", str(body.max_upload_mb))
    db.commit()
    return {"max_upload_mb": row.value}
