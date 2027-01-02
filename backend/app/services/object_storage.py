"""Private files. Keep the application URL and ACLs independent of bucket location."""
from contextlib import closing
from dataclasses import dataclass, field
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import logging
import mimetypes
from pathlib import Path
import re
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import delete, event, select
from sqlalchemy.orm import Session, object_session

from ..config import settings
from ..models import Attachment, FeaturePrdImage, RatingImage, SupportImage
from ..models.core import PendingImageDelete

log = logging.getLogger(__name__)
_KINDS = {FeaturePrdImage: 'prd', RatingImage: 'rating', SupportImage: 'support'}
_KEY = re.compile(r'kone/v1/(prd|rating|support|attachment|archive|asset|execution)/[0-9a-f]{32}-([0-9a-f]{64})')
_MAX = 32 * 1024**2  # The largest permitted diagram upload.
MAX_FILE = 128 * 1024**2
_STATE = 'kone.image.transactions'


@lru_cache(maxsize=2)
def make_client(*, endpoint, bucket, access_key, secret_key, region, addressing_style):
    """Explicit credentials only. Do not use developer profiles or instance metadata."""
    url = urlsplit(endpoint)
    local = url.hostname in ('127.0.0.1', 'localhost', '::1')
    if (not all(s and s.strip() for s in (endpoint, bucket, access_key, secret_key, region))
            or not url.hostname or url.username is not None or url.query or url.fragment
            or url.path not in ('', '/') or addressing_style not in ('auto', 'virtual', 'path')
            or not (url.scheme == 'https' or (local and url.scheme == 'http'))):
        raise ValueError('请核对私有对象存储配置，非本机服务须使用 HTTPS')
    import boto3
    from botocore.config import Config

    config = Config(signature_version='s3v4', s3={'addressing_style': addressing_style},
                    connect_timeout=3, read_timeout=30, max_pool_connections=24, retries={'total_max_attempts': 2},
                    request_checksum_calculation='when_required', response_checksum_validation='when_required',
                    proxies={} if local else None)
    return boto3.session.Session().client('s3', endpoint_url=endpoint, region_name=region, config=config,
                                          aws_access_key_id=access_key, aws_secret_access_key=secret_key)


def _client():
    return make_client(endpoint=settings.OBJECT_STORAGE_ENDPOINT, bucket=settings.OBJECT_STORAGE_BUCKET,
                       access_key=settings.OBJECT_STORAGE_ACCESS_KEY, secret_key=settings.OBJECT_STORAGE_SECRET_KEY,
                       region=settings.OBJECT_STORAGE_REGION, addressing_style=settings.OBJECT_STORAGE_ADDRESSING_STYLE)


def read_bytes(client, bucket, key):
    match = _KEY.fullmatch(key)
    if not match:
        raise ValueError('图片对象标识无效')
    response = client.get_object(Bucket=bucket, Key=key)
    with closing(response['Body']) as stream:
        length = response['ContentLength']
        is_file = match[1] in ('attachment', 'archive', 'asset')
        if not (0 if is_file else 1) <= length <= (MAX_FILE if is_file else _MAX):
            raise ValueError('图片大小异常')
        data = stream.read(length + 1)
    if len(data) != length or sha256(data).hexdigest() != match[2]:
        raise ValueError('图片完整性校验失败')
    return data


def read(image):
    """Call only after the caller has authorized this exact image and parent."""
    if not image.object_key:
        return image.data
    try:
        if settings.OBJECT_STORAGE_BACKEND != 's3':
            raise ValueError('对象存储未启用')
        return read_bytes(_client(), settings.OBJECT_STORAGE_BUCKET, image.object_key)
    except Exception as exc:
        log.warning('Private image read unavailable (%s)', type(exc).__name__)
        raise HTTPException(503, '图片存储暂不可用，请稍后重试或联系管理员') from None


@dataclass
class _Changes:
    created: set[str] = field(default_factory=set)
    snapshots: set[Path] = field(default_factory=set)
    retired: set[str] = field(default_factory=set)
    committed: bool = False


def _changes(db):
    tx = db.get_nested_transaction() or db.get_transaction() or db.begin()
    return db.info.setdefault(_STATE, {}).setdefault(tx, _Changes())


def write_snapshot(db, path: Path, data: bytes):
    """Track only newly created local snapshots, including per-task savepoints."""
    changes = _changes(db)
    with path.open("xb") as stream:
        changes.snapshots.add(path)
        stream.write(data)


def store(db, image):
    if settings.OBJECT_STORAGE_BACKEND == 'database':
        return image
    data = image.data
    key = f'kone/v1/{_KINDS[type(image)]}/{uuid4().hex}-{sha256(data).hexdigest()}'
    changes = _changes(db)
    try:
        _client().put_object(Bucket=settings.OBJECT_STORAGE_BUCKET, Key=key, Body=data,
                             ContentType=image.media_type)
    except Exception as exc:
        log.warning('Private image write unavailable (%s)', type(exc).__name__)
        raise HTTPException(503, '图片存储暂不可用，图片未保存，请稍后重试或联系管理员') from None
    changes.created.add(key)
    # The legacy column is NOT NULL. An empty value is never a read fallback for a remote key.
    image.object_key, image.data = key, b''
    return image


def _store_id():
    # A cutover must never replay an old deletion against a newly configured bucket.
    location = settings.OBJECT_STORAGE_ENDPOINT.rstrip('/') + '/' + settings.OBJECT_STORAGE_BUCKET
    return sha256(location.encode()).hexdigest()


def _deletions(keys):
    location = _store_id()
    return [dict(object_key=key, store_id=location) for key in keys]


def retire(db, keys):
    """Queue deletion in the same transaction as the row removal, including cascades."""
    keys = {key for key in keys if key and _KEY.fullmatch(key)}
    if not keys:
        return
    changes = _changes(db)
    new = keys - changes.retired
    if new:
        db.connection().execute(PendingImageDelete.__table__.insert(), _deletions(new))
        changes.retired.update(new)


def delete_rows(db, model, *conditions):
    if model not in _KINDS or not conditions:
        raise ValueError('请限定图片删除范围')
    stmt = delete(model).where(*conditions).returning(model.object_key).execution_options(synchronize_session=False)
    retire(db, db.scalars(stmt))


@event.listens_for(Attachment, 'after_delete')
@event.listens_for(SupportImage, 'after_delete')
def _file_removed(mapper, connection, image):
    # Deleting a ticket via its ORM relationship also removes its screenshots.
    retire(object_session(image), [image.object_key])


def _remove(keys):
    removed = []
    for key in keys:
        if not _KEY.fullmatch(key):
            continue
        try:
            _client().delete_object(Bucket=settings.OBJECT_STORAGE_BUCKET, Key=key)
            removed.append(key)
        except Exception as exc:
            log.warning('Private image cleanup unavailable (%s)', type(exc).__name__)
            break  # Bound the cost of an outage. The remaining rows can be retried.
    return removed


def retry_deletes(engine):
    """An interrupted delete is safe to repeat. No database transaction spans S3 I/O."""
    if settings.OBJECT_STORAGE_BACKEND != 's3':
        return
    t = PendingImageDelete.__table__
    try:
        with engine.connect() as conn:
            keys = conn.scalars(select(t.c.object_key).where(t.c.store_id == _store_id()).limit(50)).all()
        removed = _remove(keys)
        if removed:
            with engine.begin() as conn:
                conn.execute(delete(t).where(t.c.object_key.in_(removed)))
    except Exception as exc:
        log.warning('Pending image cleanup deferred (%s)', type(exc).__name__)


@event.listens_for(Session, 'after_commit')
def _committed(db):
    if _STATE in db.info:
        _changes(db).committed = True


@event.listens_for(Session, 'after_transaction_end')
def _finish(db, tx):
    # Session.close() can discard an uncommitted upload without an explicit rollback.
    pending = db.info.get(_STATE)
    changes = pending.pop(tx, None) if pending else None
    if not changes:
        return
    if changes.committed and tx.parent is not None:
        parent = pending.setdefault(tx.parent, _Changes())
        parent.created.update(changes.created)
        parent.snapshots.update(changes.snapshots)
        parent.retired.update(changes.retired)
    elif not changes.committed:
        for path in changes.snapshots:
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                log.warning("Local snapshot cleanup failed (%s)", type(exc).__name__)
        # Rollback has already discarded the original SQL transaction. Preserve a
        # separate cleanup receipt if the bucket happens to be offline as well.
        remaining = changes.created.difference(_remove(changes.created))
        if remaining:
            try:
                with db.get_bind().begin() as conn:
                    conn.execute(PendingImageDelete.__table__.insert(), _deletions(remaining))
            except Exception as exc:
                log.error('Could not queue %s rolled-back images (%s)', len(remaining), type(exc).__name__)
    elif changes.retired:
        retry_deletes(db.get_bind())
    if not pending:
        db.info.pop(_STATE, None)


def read_file(key):
    """Only server-side keys may be passed here, after resolving business permissions."""
    try:
        if settings.OBJECT_STORAGE_BACKEND != 's3':
            raise ValueError('对象存储未启用')
        return read_bytes(_client(), settings.OBJECT_STORAGE_BUCKET, key)
    except Exception as exc:
        log.warning('Private file read unavailable (%s)', type(exc).__name__)
        raise HTTPException(503, '文件存储暂不可用，请稍后重试或联系管理员') from None


def read_attachment(att):
    if att.object_key:
        return read_file(att.object_key)
    return Path(att.stored_path).read_bytes()


def file_mime(name, supplied=''):
    mime = supplied or mimetypes.guess_type(str(name))[0] or ''
    return mime if re.fullmatch(r'[a-zA-Z0-9.+_-]+/[a-zA-Z0-9.+_-]+', mime) else 'application/octet-stream'


def _put_file(db, kind, data, mime):
    if len(data) > MAX_FILE:
        raise HTTPException(413, '文件超过对象存储单文件上限')
    key = f'kone/v1/{kind}/{uuid4().hex}-{sha256(data).hexdigest()}'
    changes = _changes(db)
    try:
        _client().put_object(Bucket=settings.OBJECT_STORAGE_BUCKET, Key=key, Body=data, ContentType=mime)
    except Exception as exc:
        log.warning('Private file write unavailable (%s)', type(exc).__name__)
        raise HTTPException(503, '文件存储暂不可用，文件未保存，请稍后重试或联系管理员') from None
    changes.created.add(key)
    return key


def store_attachment(db, att, data):
    if settings.OBJECT_STORAGE_BACKEND == 's3':
        old_key = att.object_key
        att.object_key = _put_file(db, 'attachment', data, file_mime(att.filename, att.mime))
        if old_key:
            retire(db, [old_key])
    return att


def archive_paths(doc, skipped):
    """Only traverse the original and its referenced local assets, never sibling directories."""
    from . import archive_knowledge as ak
    yield '', Path(doc.local_path)
    seen = set()
    for img in ak.extract_local_images(doc):
        try:
            name = ak.manifest_name(doc, img['ref'])
            if name in seen:
                continue
            seen.add(name)
            path = ak._asset_path(doc, name)
        except HTTPException as exc:
            skipped(img['ref'], exc.status_code)
            continue
        yield name, path


def file_bytes(path):
    before = path.stat()
    if before.st_size > MAX_FILE:
        raise HTTPException(413, '文件超过对象存储单文件上限')
    with path.open('rb') as src:
        data = src.read(before.st_size + 1)
    after = path.stat()
    if (len(data) != before.st_size or before.st_mtime_ns != after.st_mtime_ns
            or before.st_ino != after.st_ino):
        raise HTTPException(409, '文件正在更新，请稍后重试')
    return data, before.st_mtime_ns


def recover_exported_png(db, doc, ref):
    """Maintenance only. Caller locks the archive and checks the approved export root."""
    from PIL import Image
    from . import archive_knowledge as ak

    name = ak.exported_bin_name(doc, ref)
    old = doc.object_manifest or {}
    if (settings.OBJECT_STORAGE_BACKEND != 's3' or not doc.local_path or not name
            or name in old or not any(i['ref'] == ref for i in ak.extract_local_images(doc))):
        raise HTTPException(400, '仅可修复当前语雀归档中尚未迁移的导出图片')
    path = ak._asset_path(doc, name)
    if path.stat().st_size > _MAX:
        raise HTTPException(413, '图片过大')
    data, stamp = file_bytes(path)
    try:
        with Image.open(BytesIO(data), formats=['PNG']) as image:
            if image.width * image.height > 64_000_000 or not data.endswith(b'\x00\x00\x00\x00IEND\xaeB\x60\x82'):
                raise ValueError
            image.verify()
        with Image.open(BytesIO(data), formats=['PNG']) as image:
            image.load()
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise HTTPException(422, '无法校验为完整 PNG 图片') from None
    key = _put_file(db, 'asset', data, 'image/png')
    if read_file(key) != data:
        raise HTTPException(503, '归档图片回读不一致')
    doc.object_manifest = {**old, name: dict(key=key, size=len(data), mtime_ns=stamp, mime='image/png')}


def sync_archive(db, doc, original=None):
    """Refresh changed files only. Retain migrated assets if local backups went away."""
    if settings.OBJECT_STORAGE_BACKEND != 's3' or not doc.local_path:
        return
    old = doc.object_manifest or {}
    manifest = {}
    if ':upload' in old:
        manifest[':upload'] = old[':upload']

    def retain(ref, code):
        if code == 404:
            from .archive_knowledge import manifest_name
            name = manifest_name(doc, ref)
            if name in old:
                manifest[name] = old[name]

    def put(name, data, stamp, mime):
        previous = old.get(name, {})
        key = previous.get('key', '')
        if not key.endswith('-' + sha256(data).hexdigest()):
            key = _put_file(db, 'archive' if name in ('', ':upload') else 'asset', data, mime)
        manifest[name] = dict(key=key, size=len(data), mtime_ns=stamp, mime=mime)

    for name, path in archive_paths(doc, retain):
        if not name and not path.exists() and '' in old:
            manifest[''] = old['']
            continue
        data, stamp = file_bytes(path)
        if name.endswith('.bin'):
            # An offline check applies only to those exact bytes, never a replacement binary.
            if not old[name]['key'].endswith('-' + sha256(data).hexdigest()):
                raise HTTPException(409, '已修复的语雀图片发生变化，请重新核对原图')
            manifest[name] = old[name]
        else:
            put(name, data, stamp, file_mime(path))
    if original is not None:
        filename, data, mime = original
        put(':upload', data, 0, file_mime(filename, mime))
    if manifest != old:
        doc.object_manifest = manifest
        retire(db, {v['key'] for v in old.values()} - {v['key'] for v in manifest.values()})
