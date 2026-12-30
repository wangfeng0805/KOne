"""The rehearsal runs the real app with a disposable DB and unrelated credentials."""
import os
from pathlib import Path
import subprocess
import sys

import pytest
from test_core import client
from app.db import SessionLocal
from app.models import User


def test_no_demo_controls_in_regular_app(client):
    assert "/static/demo.js" not in client.get("/").text
    assert client.post("/api/demo/cleanup", json={"confirmed": True}).status_code == 404


def test_demo_cannot_replace_existing_users(client):
    from app.demo import populate, ROLES
    with SessionLocal() as db:
        db.add(User(username="outsider", password_hash="!"))
        db.flush()
        with pytest.raises(RuntimeError, match="空白"):
            populate(db, {role:"only-a-fixture" for role in ROLES})
        db.rollback()


def test_demo_settings_never_inherit_production(tmp_path):
    # Only inspect the settings object. No DB connection, app startup or API call.
    env = {k: v for k, v in os.environ.items() if k not in {"KASIQA_TEST_MODE", "PYTEST_CURRENT_TEST"}}
    env.update(KONE_DEMO="1", DATABASE_URL="postgresql://invalid", DATA_DIR=str(tmp_path),
               OPENAI_API_KEY="inherited", ZENTAO_PASSWORD="inherited", OBJECT_STORAGE_BACKEND="s3",
               JWT_SECRET="inherited", ADMIN_PASSWORD="inherited", QDRANT_URL="https://invalid")
    result = subprocess.run([sys.executable, "-B", "-c", """
from pathlib import Path
from app.config import settings as s, demo_dir
assert s.DATABASE_URL == "sqlite:///" + demo_dir.name + "/demo.db"
assert s.DATA_DIR == demo_dir.name
assert s.OBJECT_STORAGE_BACKEND == "database"
assert s.JWT_SECRET != 'inherited' and s.ADMIN_PASSWORD != 'inherited'
assert not (s.ZENTAO_PASSWORD or s.OPENAI_API_KEY or s.QDRANT_URL or s.AI_ALLOW_CLOUD_DATA)
assert not s.LOCAL_CHAT_MODEL and s.EMBED_PROVIDER == "off"
print(demo_dir.name)
"""], env=env, cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert not Path(result.stdout.strip()).exists()
    assert not list(tmp_path.iterdir())
