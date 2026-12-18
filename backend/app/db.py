from pathlib import Path

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import settings

_is_sqlite = settings.DATABASE_URL.startswith("sqlite")
if _is_sqlite:
    Path(settings.DATABASE_URL.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)

engine = create_engine(
    settings.DATABASE_URL,
    connect_args={"check_same_thread": False} if _is_sqlite else {},
    pool_pre_ping=True,
)

if _is_sqlite:
    @event.listens_for(engine, "connect")
    def _sqlite_pragma(conn, _):  # WAL 让 10–20 人并发读写足够顺畅
        cur = conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ensure_schema() -> None:
    """无损补齐新增列，兼容已有 PostgreSQL / SQLite 库。"""
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    alters: list[str] = []
    if "test_cases" in tables:
        cols = {c["name"] for c in insp.get_columns("test_cases")}
        for col in ("product", "module_name", "menu_l1", "menu_l2"):
            if col not in cols:
                alters.append(f"ALTER TABLE test_cases ADD COLUMN {col} VARCHAR(128) NOT NULL DEFAULT ''")
    if "attachments" in tables:
        cols = {c["name"] for c in insp.get_columns("attachments")}
        if "kind" not in cols:
            alters.append("ALTER TABLE attachments ADD COLUMN kind VARCHAR(32) NOT NULL DEFAULT 'attachment'")
        if "extracted_text" not in cols:
            alters.append("ALTER TABLE attachments ADD COLUMN extracted_text TEXT NOT NULL DEFAULT ''")
        if "source_type" not in cols:
            alters.append("ALTER TABLE attachments ADD COLUMN source_type VARCHAR(32) NOT NULL DEFAULT 'upload'")
        if "source_url" not in cols:
            alters.append("ALTER TABLE attachments ADD COLUMN source_url VARCHAR(1024) NOT NULL DEFAULT ''")
    if alters:
        with engine.begin() as conn:
            for sql in alters:
                conn.execute(text(sql))
