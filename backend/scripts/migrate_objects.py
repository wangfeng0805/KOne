"""盘点 KOne 图片、附件和归档引用，按原键复制到另一个 S3 兼容服务，或单独验证目标桶。"""
from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import create_engine, func, select
from sqlalchemy.engine import Engine, URL

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _images() -> tuple[tuple[str, type], ...]:
    from app.models import Attachment, FeaturePrdImage, RatingImage, SupportImage

    return (("prd", FeaturePrdImage), ("support", SupportImage), ("rating", RatingImage),
            ("attachment", Attachment))


def _database() -> Engine:
    from app.db import engine

    if engine.dialect.name != "sqlite":
        return engine
    # The application engine enables WAL on connect. Open only an existing SQLite file.
    return create_engine(URL.create(
        "sqlite", database=Path(engine.url.database).resolve().as_uri(),
        query={"mode": "ro", "uri": "true"},
    ))


def _inventory(db: Engine) -> None:
    with db.connect() as conn:
        counts = {
            name: conn.scalar(select(func.count(model.id)).where(model.object_key != ""))
            for name, model in _images()
        }
    counts.update(archive=0, asset=0)
    for kind, *_ in _archive_references(db, 200):
        counts[kind] += 1
    print(*(f"{name}={n}" for name, n in counts.items()), f"total={sum(counts.values())}")


def _archive_references(db: Engine, batch_size: int) -> Iterator[tuple[str, int, str, str]]:
    from app.models import ArchiveDocument as Doc

    query = (select(Doc.id, Doc.object_manifest).where(Doc.object_manifest.is_not(None))
             .order_by(Doc.id).limit(batch_size))
    last = None
    while True:
        with db.connect() as conn:
            rows = conn.execute(query if last is None else query.where(Doc.id > last)).all()
        for row_id, entries in rows:
            for name, entry in (entries or {}).items():
                kind = "archive" if name in ("", ":upload") else "asset"
                yield kind, row_id, entry["key"], entry["mime"]
        if len(rows) < batch_size:
            return
        last = rows[-1].id


def _references(db: Engine, batch_size: int) -> Iterator[tuple[str, int | str, str, str]]:
    for kind, model in _images():
        mime = model.mime if kind == "attachment" else model.media_type
        query = (select(model.id, model.object_key, mime)
                 .where(model.object_key != "").order_by(model.id).limit(batch_size))
        last = None
        while True:
            # Close each read transaction before doing network I/O.
            with db.connect() as conn:
                batch = conn.execute(query if last is None else query.where(model.id > last)).all()
            for row_id, key, mime in batch:
                if kind == "attachment":
                    from app.services.object_storage import file_mime
                    mime = file_mime("", mime)
                yield kind, row_id, key, mime
            if len(batch) < batch_size:
                break
            last = batch[-1].id
    yield from _archive_references(db, batch_size)


def _transfer(source: Any, target: Any, bucket: str, key: str, mime: str) -> str:
    from botocore.exceptions import ClientError

    from app.config import settings
    from app.services.object_storage import read_bytes

    # read_bytes checks the key format and the SHA-256 embedded in it.
    try:
        read_bytes(target, bucket, key)
        return "verified" if source is None else "skipped"
    except ClientError as exc:
        if source is None or exc.response["Error"]["Code"] != "NoSuchKey":
            raise

    data = read_bytes(source, settings.OBJECT_STORAGE_BUCKET, key)
    try:
        target.put_object(Bucket=bucket, Key=key, Body=data, ContentType=mime, IfNoneMatch="*")
    except ClientError as exc:
        if exc.response["Error"]["Code"] not in {"PreconditionFailed", "412"}:
            raise
        # Another writer won the race. Accept only the expected bytes.
        read_bytes(target, bucket, key)
        return "skipped"
    read_bytes(target, bucket, key)
    return "copied"


def _error_name(exc: Exception) -> str:
    from botocore.exceptions import ClientError

    if isinstance(exc, ClientError):
        code = exc.response.get("Error", {}).get("Code")
        if code in ("NoSuchKey", "NoSuchBucket", "AccessDenied", "InvalidAccessKeyId", "SignatureDoesNotMatch"):
            return code
    return type(exc).__name__


def _conditional_writes(target: Any, bucket: str) -> bool:
    """Some S3-compatible services silently ignore If-None-Match on PUT."""
    from botocore.exceptions import ClientError

    key = "kone/v1/probe/" + uuid4().hex
    marker = dict(Bucket=bucket, Key=key, ContentType="application/octet-stream", IfNoneMatch="*")
    target.put_object(**marker, Body=b"one")
    try:
        target.put_object(**marker, Body=b"two")
    except ClientError as exc:
        if exc.response["Error"]["Code"] in {"PreconditionFailed", "412"}:
            return True
        raise
    finally:
        target.delete_object(Bucket=bucket, Key=key)
    return False


def _migrate(db: Engine, copy: bool, batch_size: int, *, exclusive_target: bool = False) -> int:
    from app.config import settings
    from app.services import object_storage

    if copy and settings.OBJECT_STORAGE_BACKEND != "s3":
        print("复制要求源配置 OBJECT_STORAGE_BACKEND=s3", file=sys.stderr)
        return 1
    options = {}
    for field in ("endpoint", "bucket", "access_key", "secret_key", "region"):
        name = "TARGET_S3_" + field.upper()
        if not (value := os.getenv(name, "")).strip():
            print(f"缺少环境变量 {name}", file=sys.stderr)
            return 1
        options[field] = value
    options["addressing_style"] = os.getenv("TARGET_S3_ADDRESSING_STYLE", "auto")
    target = object_storage.make_client(**options)
    source = object_storage._client() if copy else None
    if (copy and settings.OBJECT_STORAGE_BUCKET == options["bucket"]
            and settings.OBJECT_STORAGE_ENDPOINT.rstrip("/").lower() == options["endpoint"].rstrip("/").lower()):
        print("源与目标的地址和桶名相同，请确认目标是独立副本。", file=sys.stderr)
        return 1
    if copy and not exclusive_target and not _conditional_writes(target, options["bucket"]):
        print("目标服务忽略条件写入，已停止复制。仅在确保目标桶由迁移程序独占写入后使用 --exclusive-target。", file=sys.stderr)
        return 1
    counts = Counter()
    for kind, row_id, key, mime in _references(db, batch_size):
        try:
            result = _transfer(source, target, options["bucket"], key, mime)
        except Exception as exc:
            # SDK errors can contain connection details. Report only the reference and error type.
            print(f"{kind} id={row_id} 失败 ({_error_name(exc)})", file=sys.stderr)
            result = "failed"
        counts[result] += 1
    print(f"total={counts.total()} copied={counts['copied']} skipped={counts['skipped']} "
          f"verified={counts['verified']} failed={counts['failed']}")
    return int(counts["failed"] > 0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--copy", action="store_true", help="复制缺失对象，并回读核对")
    modes.add_argument("--verify-only", action="store_true", help="只核对目标，不访问源桶")
    parser.add_argument("--exclusive-target", action="store_true",
                        help="仅与 --copy 合用。确认当前迁移进程独占目标桶写入，跳过并发写保护探测")
    parser.add_argument("--batch-size", type=int, default=200, help="每批读取的图片引用数，默认 200")
    args = parser.parse_args(argv)
    if args.exclusive_target and not args.copy:
        parser.error("--exclusive-target 只能与 --copy 一起使用")
    if args.batch_size <= 0:
        parser.error("--batch-size 必须为正整数")
    try:
        db = _database()
        if args.copy or args.verify_only:
            return _migrate(db, args.copy, args.batch_size, exclusive_target=args.exclusive_target)
        _inventory(db)
        return 0
    except Exception as exc:
        print(f"操作中止，请检查数据库、依赖和存储配置 ({type(exc).__name__})", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
