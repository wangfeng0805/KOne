"""Synthetic references and S3 responses only. Never use application data or credentials."""
import hashlib
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/migrate_objects.py"


def test_direct_entry_offers_explicit_copy_and_verify_modes():
    help_text = subprocess.run(
        [sys.executable, "-B", SCRIPT, "--help"], capture_output=True, text=True,
        env={"KASIQA_TEST_MODE": "1"}, timeout=10,
    )
    assert help_text.returncode == 0, help_text.stderr
    assert "--copy" in help_text.stdout and "--verify-only" in help_text.stdout


def key(kind, data):
    return f"kone/v1/{kind}/{'a' * 32}-{hashlib.sha256(data).hexdigest()}"


FILES = {
    key("prd", b"p"): (b"p", "image/png"),
    key("support", b"s"): (b"s", "image/jpeg"),
    key("rating", b"r"): (b"r", "image/webp"),
    key("rating", b"r2"): (b"r2", "image/png"),
}


@pytest.fixture
def script(monkeypatch):
    from scripts import migrate_objects

    db = create_engine("sqlite:///:memory:")
    with db.begin() as conn:
        for table, kind in (("feature_prd_images", "prd"), ("support_images", "support"),
                            ("rating_images", "rating")):
            pk = "TEXT" if kind == "prd" else "INTEGER"
            conn.exec_driver_sql(
                f"CREATE TABLE {table}(id {pk} PRIMARY KEY, object_key TEXT, media_type TEXT, data BLOB)"
            )
            rows = [(k, mime, b"") for k, (_, mime) in FILES.items() if k.startswith(f"kone/v1/{kind}/")]
            rows += [(None, "image/jpeg", b"old"), ("", "image/jpeg", b"old")]
            conn.exec_driver_sql(
                f"INSERT INTO {table} VALUES (?, ?, ?, ?)",
                [(i, *row) for i, row in enumerate(rows, 1)],
            )
        conn.exec_driver_sql("CREATE TABLE attachments(id INTEGER PRIMARY KEY, object_key TEXT, mime TEXT)")
        conn.exec_driver_sql("CREATE TABLE archive_documents(id INTEGER PRIMARY KEY, object_manifest JSON)")
        conn.exec_driver_sql("PRAGMA query_only=ON")

    @event.listens_for(db, "before_cursor_execute")
    def read_only(conn, cursor, sql, params, ctx, many):
        assert sql.lstrip().upper().startswith("SELECT")
        assert ".data" not in sql and "*" not in sql
        if "count(" not in sql:
            assert " LIMIT " in sql and "ORDER BY" in sql

    monkeypatch.setattr(migrate_objects, "_database", lambda: db)
    for name in ("ENDPOINT", "BUCKET", "ACCESS_KEY", "SECRET_KEY", "REGION", "ADDRESSING_STYLE"):
        monkeypatch.delenv("TARGET_S3_" + name, raising=False)
    yield migrate_objects
    db.dispose()


def test_default_counts_only_external_references_without_credentials(script, capsys):
    assert script.main([]) == 0
    output = capsys.readouterr().out
    assert "prd=1" in output and "support=1" in output and "rating=2" in output
    assert "total=4" in output and "kone/v1/" not in output


@pytest.mark.parametrize("args", [["--copy", "--verify-only"], ["--batch-size", "0"], ["--cop"]])
def test_rejects_ambiguous_or_unsafe_options(script, args):
    with pytest.raises(SystemExit) as exc:
        script.main(args)
    assert exc.value.code == 2


def test_failed_database_read_is_nonzero_and_redacted(script, monkeypatch, capsys):
    def offline():
        raise OSError("sensitive-connection-info")

    monkeypatch.setattr(script, "_database", offline)
    assert script.main([]) != 0
    out, err = capsys.readouterr()
    assert err and "sensitive-connection-info" not in out + err


class Bucket:
    def __init__(self, name, files):
        self.name = name
        self.files = dict(files)
        self.reads = []
        self.writes = []

    def get_object(self, *, Bucket, Key):
        from io import BytesIO
        from botocore.exceptions import ClientError

        assert Bucket == self.name
        self.reads.append(Key)
        if Key not in self.files:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        data, mime = self.files[Key]
        return {"Body": BytesIO(data), "ContentLength": len(data), "ContentType": mime}

    def put_object(self, *, Bucket, Key, Body, ContentType, IfNoneMatch):
        from botocore.exceptions import ClientError

        if Key.startswith("kone/v1/probe/"):
            assert Bucket == self.name and IfNoneMatch == "*"
            if Key in self.files:
                raise ClientError({"Error": {"Code": "PreconditionFailed"}}, "PutObject")
            self.files[Key] = (Body, ContentType)
            return
        assert Bucket == self.name and IfNoneMatch == "*" and Key not in self.files
        self.writes.append(Key)
        self.files[Key] = (Body, ContentType)

    def delete_object(self, *, Bucket, Key):
        assert Bucket == self.name and Key.startswith("kone/v1/probe/")
        del self.files[Key]


@pytest.fixture
def stores(script, monkeypatch):
    from app.config import settings
    from app.services import object_storage

    src, dst = Bucket("old", FILES), Bucket("new", {})
    options = dict(endpoint="https://example.invalid", bucket="new", access_key="mock-user",
                   secret_key="mock-password", region="example", addressing_style="path")
    for name, value in options.items():
        monkeypatch.setenv(f"TARGET_S3_{name.upper()}", value)

    def make_client(**kw):
        assert kw == options
        return dst

    monkeypatch.setattr(settings, "OBJECT_STORAGE_BACKEND", "s3")
    monkeypatch.setattr(settings, "OBJECT_STORAGE_BUCKET", "old")
    monkeypatch.setattr(object_storage, "_client", lambda: src)
    monkeypatch.setattr(object_storage, "make_client", make_client)
    return src, dst


def test_copy_in_batches_preserves_keys_mime_and_bytes_then_skips_verified(script, stores, capsys):
    src, dst = stores
    assert script.main(["--copy", "--batch-size", "1"]) == 0
    assert src.files == dst.files == FILES and not src.writes
    assert dst.writes == src.reads == list(FILES)
    assert dst.reads == [k for k in FILES for _ in range(2)]
    assert "copied=4" in capsys.readouterr().out

    assert script.main(["--copy"]) == 0
    assert dst.writes == src.reads == list(FILES)
    out, err = capsys.readouterr()
    assert "skipped=4" in out and "mock-" not in out + err


def test_verify_never_needs_source_and_never_writes(script, stores, monkeypatch, capsys):
    from app.config import settings
    from app.services import object_storage

    src, dst = stores
    monkeypatch.setattr(settings, "OBJECT_STORAGE_BACKEND", "database")
    monkeypatch.setattr(object_storage, "_client", lambda: pytest.fail("source accessed"))
    dst.files.update(FILES)
    assert script.main(["--verify-only"]) == 0
    assert "verified=4" in capsys.readouterr().out
    del dst.files[next(iter(FILES))]
    assert script.main(["--verify-only"]) != 0
    dst.files[next(iter(FILES))] = (b"wrong", "image/png")
    assert script.main(["--verify-only"]) != 0
    assert not src.reads and not src.writes and not dst.writes


def test_refuse_conflicting_target_and_bad_source(script, stores):
    src, dst = stores
    first = next(iter(FILES))
    dst.files[first] = (b"conflict", "image/jpeg")
    assert script.main(["--copy"]) != 0
    assert first in dst.reads and dst.files[first][0] == b"conflict" and first not in dst.writes
    del dst.files[first]
    src.files[first] = (b"corrupt", "image/png")
    assert script.main(["--copy"]) != 0
    assert first in src.reads and first not in dst.writes


def test_catches_corrupt_write_on_readback(script, stores, monkeypatch):
    _, dst = stores
    put = dst.put_object

    def corrupt(**kwargs):
        put(**{**kwargs, "Body": b"corrupt"})

    monkeypatch.setattr(dst, "put_object", corrupt)
    assert script.main(["--copy"]) != 0
    assert dst.writes and dst.reads.count(dst.writes[0]) == 2


@pytest.mark.parametrize("error", ["AccessDenied", "NoSuchBucket", "timeout"])
def test_never_treat_network_permission_or_bucket_errors_as_missing(script, stores, monkeypatch, capsys, error):
    from botocore.exceptions import ClientError

    src, dst = stores

    def reject(**kwargs):
        if error == "timeout":
            raise TimeoutError("mock-user mock-password")
        raise ClientError({"Error": {"Code": error, "Message": "mock-user mock-password"}}, "GetObject")

    monkeypatch.setattr(dst, "get_object", reject)
    assert script.main(["--copy"]) != 0
    assert not dst.writes and not src.reads
    out, err = capsys.readouterr()
    assert "prd id=1" in err and "mock-" not in out + err
    assert (error if error != "timeout" else "TimeoutError") in err


def test_require_explicit_credentials_and_valid_modes(script, stores, monkeypatch, capsys):
    from app.config import settings

    src, dst = stores
    monkeypatch.setattr(settings, "OBJECT_STORAGE_BACKEND", "database")
    assert script.main(["--copy"]) != 0
    assert "OBJECT_STORAGE_BACKEND" in capsys.readouterr().err
    monkeypatch.delenv("TARGET_S3_SECRET_KEY")
    assert script.main(["--verify-only"]) != 0
    assert "TARGET_S3_SECRET_KEY" in capsys.readouterr().err
    assert not src.reads and not dst.reads and not dst.writes


@pytest.mark.parametrize("same", [True, False])
def test_racing_upload_must_still_match_and_never_trigger_overwrite(script, stores, monkeypatch, same):
    from botocore.exceptions import ClientError

    _, dst = stores
    first = next(iter(FILES))
    dst.files.update(FILES)
    del dst.files[first]
    attempts = []

    put = dst.put_object

    def raced(**kwargs):
        if kwargs["Key"].startswith("kone/v1/probe/"):
            return put(**kwargs)
        assert kwargs["IfNoneMatch"] == "*"
        attempts.append(kwargs["Key"])
        dst.files[first] = FILES[first] if same else (b"conflict", "image/png")
        raise ClientError({"Error": {"Code": "PreconditionFailed"}}, "PutObject")

    monkeypatch.setattr(dst, "put_object", raced)
    assert (script.main(["--copy"]) == 0) is same
    assert attempts == [first] and dst.reads.count(first) == 2


def test_never_echo_unknown_storage_error_code(script, stores, monkeypatch, capsys):
    from botocore.exceptions import ClientError

    _, dst = stores

    def fail(**kwargs):
        raise ClientError({"Error": {"Code": "mock-password"}}, "GetObject")

    monkeypatch.setattr(dst, "get_object", fail)
    assert script.main(["--copy"]) != 0
    out, err = capsys.readouterr()
    assert "ClientError" in err and "mock-password" not in out + err


def test_reject_when_target_looks_like_source_but_allow_read_only_recheck(script, stores, monkeypatch, capsys):
    from app.config import settings

    _, dst = stores
    dst.files.update(FILES)
    monkeypatch.setattr(settings, "OBJECT_STORAGE_ENDPOINT", "https://EXAMPLE.invalid/")
    monkeypatch.setattr(settings, "OBJECT_STORAGE_BUCKET", dst.name)
    assert script.main(["--copy"]) != 0
    out, err = capsys.readouterr()
    assert "独立副本" in err and "example.invalid" not in err.lower() and "mock-" not in out + err
    assert script.main(["--verify-only"]) == 0
    assert not capsys.readouterr().err


def test_refuse_ignored_write_condition_except_with_exclusive_target(script, stores, monkeypatch, capsys):
    src, dst = stores
    # Some S3 implementations accept IfNoneMatch but ignore it on PUT.
    put = dst.put_object

    def unconditional(**kwargs):
        if kwargs["Key"].startswith("kone/v1/probe/"):
            dst.files[kwargs["Key"]] = (kwargs["Body"], kwargs["ContentType"])
        else:
            put(**kwargs)

    monkeypatch.setattr(dst, "put_object", unconditional)
    assert script.main(["--copy"]) != 0
    assert "--exclusive-target" in capsys.readouterr().err
    assert not src.reads and not dst.files
    assert script.main(["--copy", "--exclusive-target"]) == 0
    assert dst.files == FILES
    first = next(iter(FILES))
    dst.files[first] = (b"conflict", "image/png")
    assert script.main(["--copy", "--exclusive-target"]) != 0
    assert dst.files[first][0] == b"conflict"
    with pytest.raises(SystemExit):
        script.main(["--exclusive-target", "--verify-only"])
