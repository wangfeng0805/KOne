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
from ..models import TransferGrant, User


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
    # URLs can be copied or logged. Always use the viewer's authenticated request.
    token = auth.removeprefix("Bearer ").strip()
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
    from .knowledge_acl import protect_session
    protect_session(db, user)
    return user


def require_qa(user: User = Depends(current_user), db: Session = Depends(get_db)) -> User:
    from ..ai_platform.registry import visible
    if visible(db, user).get("kasiqa", {}).get("planned", True):
        from .ai_safety import record_event
        record_event(user.username, "qa", "denied", "permission")
        raise HTTPException(403,"当前账号未分配测试角色")
    return user


def transfer_flags(user: User, jobs: list[str], grant: TransferGrant | None) -> dict[str, bool]:
    if user.role == "admin":
        return dict(download=True, export=True)
    if "QA" not in jobs or not grant:
        return dict(download=False, export=False)
    return dict(download=grant.download, export=grant.export)


def check_transfer(db: Session, user: User, action: str) -> None:
    from ..ai_platform.registry import roles
    flags = transfer_flags(user, roles(db, user), db.get(TransferGrant, user.id))
    if not flags.get(action):
        from .ai_safety import record_event
        record_event(user.username, action, "denied", "permission")
        label = "下载原件" if action == "download" else "导出用例"
        raise HTTPException(403, f"请联系管理员分配测试角色并授权「{label}」")


def require_admin(user: User = Depends(current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(403, "需要管理员权限")
    return user


def ensure_admin(db: Session) -> None:
    if not db.query(User).filter_by(username=settings.ADMIN_USER).first():
        db.add(User(username=settings.ADMIN_USER, display_name="管理员",
                    password_hash=hash_password(settings.ADMIN_PASSWORD), role="admin"))
        db.commit()
