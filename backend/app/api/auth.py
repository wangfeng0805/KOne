from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..schemas import LoginIn, UserIn
from ..services.auth import create_token, current_user, hash_password, require_admin, verify_password

router = APIRouter(prefix="/api", tags=["auth"])


def _user_out(u: User) -> dict:
    return {"id": u.id, "username": u.username, "display_name": u.display_name or u.username, "role": u.role}


@router.post("/auth/login")
def login(body: LoginIn, db: Session = Depends(get_db)):
    user = db.query(User).filter_by(username=body.username).first()
    if not user or not verify_password(body.password, user.password_hash):
        raise HTTPException(401, "用户名或密码错误")
    return {"token": create_token(user), "user": _user_out(user)}


@router.get("/auth/me")
def me(user: User = Depends(current_user)):
    return _user_out(user)


@router.get("/users")
def list_users(db: Session = Depends(get_db), _: User = Depends(current_user)):
    return [_user_out(u) for u in db.query(User).order_by(User.id)]


@router.post("/users")
def create_user(body: UserIn, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    if db.query(User).filter_by(username=body.username).first():
        raise HTTPException(400, "用户名已存在")
    u = User(username=body.username, display_name=body.display_name, role=body.role,
             password_hash=hash_password(body.password))
    db.add(u)
    db.commit()
    return _user_out(u)
