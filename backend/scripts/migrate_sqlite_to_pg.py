"""将本地 SQLite (data/testcase.db) 中的全部数据无损迁移至 PostgreSQL，并同步自增序列。

用法：
  DATABASE_URL=postgresql+psycopg://... ../.venv/bin/python scripts/migrate_sqlite_to_pg.py
"""
import os
import sys
from pathlib import Path

from sqlalchemy import create_engine, text

BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.config import settings  # noqa: E402
from app.db import Base  # noqa: E402
from app import models  # noqa: F401, E402

TABLES = ["users", "libraries", "modules", "test_cases", "case_history", "attachments"]


def main() -> None:
    sqlite_path = Path(os.environ.get("SQLITE_PATH", str(ROOT_DIR / "data" / "testcase.db")))
    pg_url = settings.DATABASE_URL
    if not pg_url.startswith("postgresql"):
        raise SystemExit(f"目标 DATABASE_URL 不是 PostgreSQL：{pg_url}")
    if not sqlite_path.exists():
        raise SystemExit(f"未找到源 SQLite 文件：{sqlite_path}")

    src_engine = create_engine(f"sqlite:///{sqlite_path}")
    dst_engine = create_engine(pg_url)
    Base.metadata.create_all(dst_engine)

    with src_engine.connect() as src, dst_engine.begin() as dst:
        # 清空目标表以便幂等重跑
        dst.execute(text("TRUNCATE TABLE attachments, case_history, test_cases, modules, libraries, users RESTART IDENTITY CASCADE"))
        for name in TABLES:
            table = Base.metadata.tables[name]
            rows = [dict(r._mapping) for r in src.execute(table.select())]
            if rows:
                # modules 自引用外键按 id 升序插入，确保父节点先于子节点（若有乱序则按 parent_id 拓扑排序）
                if name == "modules":
                    rows = _topo_modules(rows)
                for i in range(0, len(rows), 200):
                    dst.execute(table.insert(), rows[i:i + 200])
            dst.execute(text(
                f"SELECT setval(pg_get_serial_sequence('{name}', 'id'), "
                f"COALESCE((SELECT MAX(id) FROM {name}), 1), (SELECT COUNT(*) > 0 FROM {name}))"
            ))
            print(f"  {name}: migrated {len(rows)} rows")


def _topo_modules(rows: list[dict]) -> list[dict]:
    by_id = {r["id"]: r for r in rows}
    placed: set[int] = set()
    ordered: list[dict] = []

    def visit(r: dict):
        if r["id"] in placed:
            return
        pid = r.get("parent_id")
        if pid and pid in by_id and pid not in placed:
            visit(by_id[pid])
        placed.add(r["id"])
        ordered.append(r)

    for r in rows:
        visit(r)
    return ordered


if __name__ == "__main__":
    main()
