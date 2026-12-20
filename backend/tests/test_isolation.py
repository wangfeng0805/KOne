"""Regression checks for early app imports and accidentally inherited database settings."""
import os
from pathlib import Path
import subprocess
import sys

import pytest
from sqlalchemy import create_engine


def probe(code, **env):
    base = Path(__file__).resolve().parents[1]
    child = dict(os.environ, PYTHONPATH=str(base))
    for key in ("PYTEST_CURRENT_TEST", "KASIQA_TEST_MODE", "DATABASE_URL"):
        child.pop(key, None)
    child.update(env)
    return subprocess.run([sys.executable, "-c", code], env=child, cwd=base,
                          capture_output=True, text=True, timeout=20)


@pytest.mark.parametrize("start", [
    "import pytest", "from fastapi.testclient import TestClient",
    "import os; os.environ['KASIQA_TEST_MODE']='1'",
])
def test_isolated_even_before_test_core_import(start, tmp_path):
    result = probe(start + """
from app.db import engine
from app.config import settings
from pathlib import Path
import os
assert engine.url.get_backend_name() == 'sqlite'
assert not settings.CHAT_API_KEY and not settings.EMBED_API_KEY and not settings.VISION_API_KEY
assert not settings.QDRANT_URL and not settings.ZENTAO_PASSWORD
assert Path(settings.DATA_DIR) != Path(os.environ['DATA_DIR'])
assert Path(engine.url.database).parent == Path(settings.DATA_DIR)
print(settings.DATA_DIR)
""", DATA_DIR=str(tmp_path), CHAT_API_KEY="dummy", QDRANT_URL="http://127.0.0.1:1",
                   VISION_API_KEY="dummy", EMBED_API_KEY="dummy", ZENTAO_PASSWORD="dummy")
    assert result.returncode == 0, result.stderr
    assert not Path(result.stdout.strip()).exists()


@pytest.mark.parametrize("url", ["postgresql+psycopg://user:secret@127.0.0.1:1/example",
                                 "sqlite:///shared.db"])
def test_cannot_select_an_existing_database(url):
    result = probe("import pytest; from app.db import engine", DATABASE_URL=url)
    assert result.returncode != 0
    assert "DATABASE_URL" in result.stderr and "secret" not in result.stderr


def test_preloaded_engine_stops_collection(tmp_path):
    # Simulate a caller importing app.db before pytest.main(). Never open the decoy.
    file = tmp_path / "decoy.db"
    result = probe("""
from app.db import engine
import pytest
raise SystemExit(pytest.main(['--collect-only', '-q', 'tests/test_p0.py']))
""", DATABASE_URL=f"sqlite:///{file}")
    assert result.returncode != 0 and "测试数据库" in result.stderr
    assert not file.exists()


def test_preloaded_engine_cannot_connect_after_pytest_import(tmp_path):
    file = tmp_path / "decoy.db"
    result = probe("""
from app.db import engine
import pytest
engine.connect()
""", DATABASE_URL=f"sqlite:///{file}")
    assert result.returncode != 0 and "测试数据库" in result.stderr
    assert not file.exists()


def test_cached_connection_cannot_be_reused_by_an_in_process_test(tmp_path):
    result = probe("""
from app.db import engine
with engine.connect():
    pass
from fastapi.testclient import TestClient
engine.connect()
""", DATABASE_URL=f"sqlite:///{tmp_path / 'reuse.db'}")
    assert result.returncode != 0 and "测试数据库" in result.stderr


def test_custom_postgres_engine_is_blocked_before_connect(monkeypatch):
    engine = create_engine("postgresql+psycopg://127.0.0.1:1/decoy")
    monkeypatch.setattr(engine.dialect, "connect", lambda *a, **kw: pytest.fail("driver reached"))
    with pytest.raises(RuntimeError, match="仅允许临时 SQLite"):
        engine.connect()


def test_custom_sqlite_engine_outside_fixture_directory_is_blocked(monkeypatch):
    engine = create_engine("sqlite:///shared.db")
    monkeypatch.setattr(engine.dialect, "connect", lambda *a, **kw: pytest.fail("driver reached"))
    with pytest.raises(RuntimeError, match="仅允许临时 SQLite"):
        engine.connect()
