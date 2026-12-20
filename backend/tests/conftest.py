"""Check isolation before collection, including single-file and programmatic pytest runs."""
import os
from pathlib import Path

import pytest
from sqlalchemy import event
from sqlalchemy.engine import Engine

from app.config import require_test_database, settings
from app.db import engine

require_test_database(str(engine.url))
# Child processes that load this app must also create their own temporary database.
os.environ["KASIQA_TEST_MODE"] = "1"


_allowed_roots = {Path(settings.DATA_DIR).resolve()}


@pytest.fixture(scope="session", autouse=True)
def _allow_tmp_path(tmp_path_factory):
    root = tmp_path_factory.getbasetemp().resolve()
    _allowed_roots.add(root)
    yield
    _allowed_roots.discard(root)


@event.listens_for(Engine, "do_connect")
def _only_temporary_sqlite(dialect, conn_rec, cargs, cparams):
    # Also cover dedicated engines created by migration and knowledge tests.
    if dialect.name == "sqlite" and cargs:
        if cargs[0] == ":memory:":
            return
        path = Path(cargs[0]).resolve()
        if any(path.is_relative_to(root) for root in _allowed_roots):
            return
    raise RuntimeError("自动化测试仅允许临时 SQLite 数据库")
