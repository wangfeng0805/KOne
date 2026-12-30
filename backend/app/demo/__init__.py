"""Seed a fresh, isolated rehearsal. Never merge fixtures into an existing workspace."""
from datetime import datetime
from zoneinfo import ZoneInfo

from ..config import demo_dir, require_test_database
from ..models import Library, Profile, TransferGrant, User
from ..services.auth import hash_password


ROLES = {
    "admin": ("演示管理员", []),
    "pm": ("宋棠 · 产品", ["PM"]),
    "qa": ("周航 · 测试", ["QA"]),
    "pmo": ("沈晴 · PMO", ["PROJECT_MANAGER"]),
    "dev": ("林越 · 研发", ["DEV"]),
}


def populate(db, passwords, today=None):
    """Call before normal startup so the regular index and space bootstrap see the fixtures."""
    url = str(db.get_bind().url)
    if demo_dir is None:
        require_test_database(url)
    elif url != f"sqlite:///{demo_dir.name}/demo.db":
        raise RuntimeError("禁止向正式库添加演示数据")
    if db.query(User).first() or db.query(Library).first():
        raise RuntimeError("仅可在空白演示库生成数据")
    from . import delivery, product, testing
    from ..ai_platform.spaces import bind

    today = today or datetime.now(ZoneInfo("Asia/Shanghai")).date()
    users = {}
    for name, (label, jobs) in ROLES.items():
        account = User(username=name)
        account.role = "admin" if name == "admin" else "member"
        account.display_name = label
        account.password_hash = hash_password(passwords[name])
        db.add(account)
        db.flush()
        db.add(Profile(user_id=account.id, jobs=jobs))
        users[name] = account
    db.add(TransferGrant(user_id=users["qa"].id, download=True, export=True))
    library = Library(name="产品质量 · 演示用例库", description="星港票务与青禾会员的测试资产")
    db.add(library)
    db.flush()
    bind(db, library.id)
    plans = testing.seed(db, users, library, today)
    db.flush()
    specs = product.seed(db, users, library, today)
    db.flush()
    delivery.seed(db, users, library, today, plans, specs)
    db.flush()
    return users
