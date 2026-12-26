from pathlib import Path

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import require_test_database, running_tests, settings

_is_sqlite = settings.DATABASE_URL.startswith("sqlite")
if _is_sqlite:
    Path(settings.DATABASE_URL.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)

engine = create_engine(
    settings.DATABASE_URL,
    connect_args={"check_same_thread": False} if _is_sqlite else {},
    pool_pre_ping=True,
    # Up to 32 active turns plus short dashboard, dispatch and intake requests.
    **({"max_overflow": 40} if not _is_sqlite else {}),
)


# A runner can import the app before pytest or TestClient. Guard both new and pooled connections.
@event.listens_for(engine, "do_connect")
@event.listens_for(engine, "checkout")
def _guard_test_connection(*_, _engine=engine):
    if running_tests():
        require_test_database(str(_engine.url))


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
    if "generation_jobs" in tables:
        cols = {c["name"] for c in insp.get_columns("generation_jobs")}
        if "rating" not in cols:
            alters.append("ALTER TABLE generation_jobs ADD COLUMN rating INTEGER NOT NULL DEFAULT 0")
        if "rating_comment" not in cols:
            alters.append("ALTER TABLE generation_jobs ADD COLUMN rating_comment TEXT NOT NULL DEFAULT ''")
    if "ai_runs" in tables:
        cols = {c["name"] for c in insp.get_columns("ai_runs")}
        for name, kind in (("provider", "VARCHAR(32)"), ("mode", "VARCHAR(32)"),
                           ("cached_tokens", "INTEGER"), ("pricing", "VARCHAR(32)")):
            if name not in cols:
                alters.append(f"ALTER TABLE ai_runs ADD COLUMN {name} {kind}")
    if "ai_workers" in tables:
        cols = {c["name"] for c in insp.get_columns("ai_workers")}
        if "auto_slot" not in cols:
            # Before elastic staffing, 1..5 were seeded at first use. Additional
            # workers were created by the user, and must remain permanent.
            alters.append("ALTER TABLE ai_workers ADD COLUMN auto_slot INTEGER")
            alters.append("UPDATE ai_workers SET auto_slot = number WHERE role = 'kasiqa' AND number BETWEEN 1 AND 5")
        if "temporary" not in cols:
            alters.append("ALTER TABLE ai_workers ADD COLUMN temporary BOOLEAN NOT NULL DEFAULT FALSE")
    if "ai_scheduler_policy" in tables:
        cols = {c["name"] for c in insp.get_columns("ai_scheduler_policy")}
        if "resident_count" not in cols:
            alters.append("ALTER TABLE ai_scheduler_policy ADD COLUMN resident_count INTEGER NOT NULL DEFAULT 5")
        if "burst_limit" not in cols:
            alters.append("ALTER TABLE ai_scheduler_policy ADD COLUMN burst_limit INTEGER NOT NULL DEFAULT 10")
            alters.append("UPDATE ai_scheduler_policy SET burst_limit = user_limit WHERE user_limit > 10")
        if "borrowing_enabled" not in cols:
            alters.append("ALTER TABLE ai_scheduler_policy ADD COLUMN borrowing_enabled BOOLEAN NOT NULL DEFAULT TRUE")
    if "ai_work_queue" in tables:
        cols = {c["name"] for c in insp.get_columns("ai_work_queue")}
        if "borrowed" not in cols:
            alters.append("ALTER TABLE ai_work_queue ADD COLUMN borrowed BOOLEAN NOT NULL DEFAULT FALSE")
        if "admitted_priority" not in cols:
            alters.append("ALTER TABLE ai_work_queue ADD COLUMN admitted_priority INTEGER")
        if "personal" not in cols:
            alters.append("ALTER TABLE ai_work_queue ADD COLUMN personal BOOLEAN NOT NULL DEFAULT FALSE")
        if "priority" not in cols:
            alters.append("ALTER TABLE ai_work_queue ADD COLUMN priority INTEGER NOT NULL DEFAULT 1")
            alters.append("UPDATE ai_work_queue SET priority = 0 WHERE stage <> 'reading'")
        if "enqueued_at" not in cols:
            alters.append("ALTER TABLE ai_work_queue ADD COLUMN enqueued_at TIMESTAMP")
            utc = "CURRENT_TIMESTAMP" if _is_sqlite else "(CURRENT_TIMESTAMP AT TIME ZONE 'UTC')"
            alters.append(f"UPDATE ai_work_queue SET enqueued_at = {utc} WHERE enqueued_at IS NULL")
        if "started_at" not in cols:
            alters.append("ALTER TABLE ai_work_queue ADD COLUMN started_at TIMESTAMP")
    if "ai_work_events" in tables:
        cols = {c["name"] for c in insp.get_columns("ai_work_events")}
        for col in ("job_id", "worker_id"):
            if col not in cols:
                alters.append(f"ALTER TABLE ai_work_events ADD COLUMN {col} VARCHAR(64)")
        if "uq_work_event_job_kind" not in {i["name"] for i in insp.get_indexes("ai_work_events")}:
            alters.append("CREATE UNIQUE INDEX IF NOT EXISTS uq_work_event_job_kind "
                          "ON ai_work_events (actor, job_id, kind)")
    if "test_cases" in tables:
        cols = {c["name"] for c in insp.get_columns("test_cases")}
        for col in ("product", "module_name", "menu_l1", "menu_l2"):
            if col not in cols:
                alters.append(f"ALTER TABLE test_cases ADD COLUMN {col} VARCHAR(128) NOT NULL DEFAULT ''")
        for col in ("projects", "tags"):
            if col not in cols:
                alters.append(f"ALTER TABLE test_cases ADD COLUMN {col} JSON NOT NULL DEFAULT '[]'")
            if engine.dialect.name == "postgresql":
                alters.append(f"CREATE INDEX IF NOT EXISTS ix_test_cases_{col} ON test_cases USING gin (({col}::jsonb))")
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
    if "enterprise_sources" in tables:
        cols = {c["name"] for c in insp.get_columns("enterprise_sources")}
        for name, sql_type in (("space_id","VARCHAR(32) NOT NULL DEFAULT ''"),
                               ("domain","VARCHAR(128) NOT NULL DEFAULT ''"),
                               ("knowledge_type","VARCHAR(128) NOT NULL DEFAULT 'PRD'"),
                               ("allow_product","BOOLEAN NOT NULL DEFAULT FALSE")):
            if name not in cols:
                alters.append(f"ALTER TABLE enterprise_sources ADD COLUMN {name} {sql_type}")
    if "archive_documents" in tables:
        cols = {c["name"] for c in insp.get_columns("archive_documents")}
        if "image_notes" not in cols:
            alters.append("ALTER TABLE archive_documents ADD COLUMN image_notes TEXT NOT NULL DEFAULT ''")
        if "module_name" not in cols:
            alters.append("ALTER TABLE archive_documents ADD COLUMN module_name VARCHAR(128) NOT NULL DEFAULT ''")
        if "module_names" not in cols:
            alters.append("ALTER TABLE archive_documents ADD COLUMN module_names JSON NOT NULL DEFAULT '[]'")
    if "ai_user_requirements" in tables:
        cols = {c["name"] for c in insp.get_columns("ai_user_requirements")}
        for name, sql_type in (
            ("kind", "VARCHAR(8) NOT NULL DEFAULT 'UR'"),
            ("product_line", "VARCHAR(256) NOT NULL DEFAULT ''"),
            ("executions", "VARCHAR(512) NOT NULL DEFAULT ''"),
            ("closed_reason", "VARCHAR(64) NOT NULL DEFAULT ''"),
            ("opened_by", "VARCHAR(64) NOT NULL DEFAULT ''"),
            ("opened_date", "VARCHAR(32) NOT NULL DEFAULT ''"),
            ("assigned_to", "VARCHAR(64) NOT NULL DEFAULT ''"),
            ("last_edited_date", "VARCHAR(32) NOT NULL DEFAULT ''"),
            ("external_links", "JSON NOT NULL DEFAULT '{}'"),
        ):
            if name not in cols:
                alters.append(f"ALTER TABLE ai_user_requirements ADD COLUMN {name} {sql_type}")
    if alters:
        with engine.begin() as conn:
            for sql in alters:
                conn.execute(text(sql))
