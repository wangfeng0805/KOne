"""登录：PBKDF2 密码哈希 + JWT。内部系统，10–20 人规模足够。"""
import hashlib
import hmac
import os
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import User


def hash_password(pwd: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", pwd.encode(), salt, 200_000)
    return f"{salt.hex()}${digest.hex()}"


def verify_password(pwd: str, stored: str) -> bool:
    try:
        salt_hex, digest_hex = stored.split("$", 1)
    except ValueError:
        return False
    digest = hashlib.pbkdf2_hmac("sha256", pwd.encode(), bytes.fromhex(salt_hex), 200_000)
    return hmac.compare_digest(digest.hex(), digest_hex)


def create_token(user: User) -> str:
    exp = datetime.now(timezone.utc) + timedelta(hours=settings.JWT_EXPIRE_HOURS)
    return jwt.encode({"sub": str(user.id), "exp": exp}, settings.JWT_SECRET, algorithm="HS256")


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    auth = request.headers.get("Authorization", "")
    token = auth.removeprefix("Bearer ").strip() or request.query_params.get("token", "")
    if not token:
        raise HTTPException(401, "未登录")
    try:
        payload = jwt.decode(token, settings.JWT_SECRET, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(401, "登录已过期，请重新登录")
    user = db.get(User, int(payload["sub"]))
    if not user:
        raise HTTPException(401, "用户不存在")
    # Reject overrides before any authenticated handler starts AI work.
    from ..ai_platform.model_settings import snapshot
    if user.role != "admin" and request.headers.get("X-AI-Mode") not in (None, snapshot().mode):
        raise HTTPException(403, "仅管理员可切换模型模式，请刷新页面后重试")
    request.state.metrics_actor = user.username
    return user


def require_qa(user: User = Depends(current_user), db: Session = Depends(get_db)) -> User:
    from ..ai_platform.registry import visible
    if visible(db, user).get("kasiqa", {}).get("planned", True):
        raise HTTPException(403,"当前账号未分配测试角色")
    return user


def require_admin(user: User = Depends(current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(403, "需要管理员权限")
    return user


def ensure_admin(db: Session) -> None:
    if not db.query(User).filter_by(username=settings.ADMIN_USER).first():
        db.add(User(username=settings.ADMIN_USER, display_name="管理员",
                    password_hash=hash_password(settings.ADMIN_PASSWORD), role="admin"))
        db.commit()
