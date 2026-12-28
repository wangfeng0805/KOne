"""Copy legacy KOne files into the configured private bucket, preserving original sources.

An archive and its locally available embedded images switch together. Workers only
perform file/object I/O. The coordinator rechecks source identity under a row lock
before it changes a pointer. No existing object is ever overwritten or removed.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, undefer

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings
from app.models import ArchiveDocument, Attachment, FeaturePrdImage, RatingImage, SupportImage
from app.services import object_storage as storage

TYPES = {'prd': FeaturePrdImage, 'support': SupportImage, 'rating': RatingImage,
         'attachment': Attachment, 'archive': ArchiveDocument}


def _column(model):
    return model.object_manifest if model is ArchiveDocument else model.object_key


def _identity(row):
    if isinstance(row, ArchiveDocument):
        return (row.library_id, row.source_key, row.local_path, row.content_hash, row.body_text)
    if isinstance(row, Attachment):
        return (row.stored_path, row.size, row.mime, row.case_id, row.uploaded_by)
    return (row.media_type, row.data, getattr(row, 'feature_id', None),
            getattr(row, 'job_id', None), getattr(row, 'ticket_id', None))


def _sources(row, kind, roots, skips):
    def checked(path):
        resolved = path.resolve(strict=True)
        if not any(resolved.is_relative_to(root) for root in roots) or not resolved.is_file():
            raise PermissionError('unapproved file')
        return resolved

    if kind == 'archive':
        checked(Path(row.local_path))

        def skipped(ref, status):
            skips.append([status, sha256(ref.encode()).hexdigest()])

        for name, path in storage.archive_paths(row, skipped):
            yield name, 'asset' if name else 'archive', checked(path), storage.file_mime(path)
    elif kind == 'attachment':
        yield '', kind, checked(Path(row.stored_path)), storage.file_mime(row.filename, row.mime)
    else:
        yield '', kind, None, row.media_type


def _process(row, kind, mode, roots, client, bucket):
    prior = getattr(row, _column(type(row)).key)
    info = dict(kind=kind, id=row.id)
    created, manifest, skips = [], {}, []
    stats = Counter()
    try:
        if mode == 'copy' and prior:
            return info, Counter(skipped=1), None, []
        if kind == 'archive' and not row.local_path and not prior:
            return info, Counter(text_only=1), None, []
        if mode == 'verify' and not prior:
            raise ValueError('row not yet migrated')
        if prior:
            entries = prior if kind == 'archive' else {'': dict(key=prior)}
        else:
            entries = {}
        for name, typ, path, mime in _sources(row, kind, roots, skips):
            if path is not None:
                data, stamp = storage.file_bytes(path)
            else:
                data, stamp = row.data, 0
            if kind == 'attachment' and row.size != len(data):
                raise ValueError('attachment size mismatch')
            if path is None and not data and not prior:
                raise ValueError('empty image')
            digest = sha256(data).hexdigest()
            if mode == 'verify':
                key = entries[name]['key']
                if not key.startswith('kone/v1/' + typ + '/') or not key.endswith('-' + digest):
                    raise ValueError('changed source')
                if kind == 'archive' and entries[name]['size'] != len(data):
                    raise ValueError('changed size')
            elif mode == 'copy':
                key = f'kone/v1/{typ}/{uuid4().hex}-{digest}'
                client.put_object(Bucket=bucket, Key=key, Body=data, ContentType=mime)
                created.append(key)
            else:
                key = ''
            if mode != 'inventory':
                # read_bytes validates the complete payload against the digest in the key.
                if storage.read_bytes(client, bucket, key) != data:
                    raise ValueError('readback mismatch')
            manifest[name] = dict(key=key, size=len(data), mime=mime, mtime_ns=stamp)
            stats.update(objects=1, bytes=len(data), empty=int(not data))
            stats[typ] += 1
        if mode == 'verify' and set(manifest) != set(entries):
            raise ValueError('manifest changed')
        if skips:
            info['unavailable'] = skips
            stats['missing_refs'] = sum(code == 404 for code, _ in skips)
            stats['invalid_refs'] = len(skips) - stats['missing_refs']
        info.update(count=len(manifest), bytes=stats['bytes'])
        if mode != 'inventory':
            info['keys'] = [entry['key'] for entry in manifest.values()]
            stats['verified'] = len(manifest)
        update = None
        if mode == 'copy':
            update = manifest if kind == 'archive' else manifest['']['key']
        return info, stats, update, created
    except Exception as exc:
        info['error'] = type(exc).__name__
        return info, Counter(failed=1), None, created


def _pages(engine, model, size):
    col = _column(model)
    stmt = select(model).options(undefer(col)).order_by(model.id).limit(size)
    if model not in (Attachment, ArchiveDocument):
        stmt = stmt.options(undefer(model.data))
    last = None
    while True:
        with Session(engine) as db:
            rows = db.scalars(stmt if last is None else stmt.where(model.id > last)).all()
        if not rows:
            break
        yield rows
        last = rows[-1].id


def _attach(engine, model, rows, results):
    indices = [i for i, result in enumerate(results) if result[2] is not None]
    if not indices:
        return
    col = _column(model)
    with Session(engine) as db, db.begin():
        current = {r.id: r for r in db.scalars(
            select(model).options(undefer(col)).where(model.id.in_([rows[i].id for i in indices]))
            .order_by(model.id).with_for_update())}
        for i in indices:
            live = current.get(rows[i].id)
            info, stats, pointer, _ = results[i]
            if live is None or getattr(live, col.key) or _identity(live) != _identity(rows[i]):
                info['error'] = 'SourceChanged'
                stats.clear()
                stats['failed'] = 1
                continue
            setattr(live, col.key, pointer)
            stats['copied'] = stats['objects']


def _receipt(path):
    """Limit verification to the exact cutover, even after new native S3 uploads."""
    with Path(path).open() as src:
        header = json.loads(next(src))
        if header != dict(mode='copy', store=storage._store_id()):
            raise ValueError('wrong receipt or bucket')
        return {(item['kind'], item['id']): item for item in map(json.loads, src)
                if item.get('keys') and not item.get('error')}


def run(engine, mode, roots, report, workers=8, *, receipt=None):
    if not roots or mode not in ('copy', 'verify', 'inventory') or not 1 <= workers <= 16:
        raise ValueError('invalid mode or roots')
    if receipt and mode != 'verify':
        raise ValueError('receipts are only used for verification')
    expected = _receipt(receipt) if receipt else None
    roots = [Path(p).resolve() for p in roots]
    client, bucket = None, settings.OBJECT_STORAGE_BUCKET
    if mode != 'inventory':
        if settings.OBJECT_STORAGE_BACKEND != 's3':
            raise ValueError('S3 is disabled')
        client = storage._client()
    total = Counter()
    # A report contains private object identifiers. Never print them to service logs.
    with os.fdopen(os.open(report, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'w') as output, \
            ThreadPoolExecutor(max_workers=workers) as pool:
        print(json.dumps(dict(mode=mode, store=storage._store_id())), file=output)
        for kind, model in TYPES.items():
            for rows in _pages(engine, model, 64 if kind == 'archive' else 16):
                if expected is not None:
                    rows = [row for row in rows if (kind, row.id) in expected]
                    if not rows:
                        continue
                tasks = [pool.submit(_process, row, kind, mode, roots, client, bucket) for row in rows]
                results = [t.result() for t in tasks]
                if mode == 'copy':
                    _attach(engine, model, rows, results)
                for info, stats, _, created in results:
                    if expected is not None:
                        original = expected.pop((kind, info['id']))
                        if ('error' not in info and (
                                sorted(info['keys']) != sorted(original['keys'])
                                or info['bytes'] != original['bytes']
                                or info.get('unavailable') != original.get('unavailable'))):
                            info['error'] = 'ReceiptMismatch'
                            stats.clear()
                            stats['failed'] = 1
                    if 'error' in info and created:
                        unreclaimed = set(created).difference(storage._remove(created))
                        if unreclaimed:
                            info['unreclaimed'] = sorted(unreclaimed)
                    print(json.dumps(info), file=output)
                    total.update(stats)
                output.flush()
                total['rows'] += len(rows)
                print(kind, json.dumps(total, sort_keys=True), flush=True)
        for kind, row_id in expected or ():
            print(json.dumps(dict(kind=kind, id=row_id, error='MissingRow')), file=output)
            total['failed'] += 1
    return total


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--mode', choices=('inventory', 'copy', 'verify'), default='inventory')
    parser.add_argument('--allow-root', action='append', type=Path, required=True)
    parser.add_argument('--receipt', type=Path, help='核验指定 copy 报告中的本批记录')
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--workers', type=int, choices=range(1, 17), default=8)
    args = parser.parse_args()
    from app.db import engine
    try:
        total = run(engine, args.mode, args.allow_root, args.report, args.workers, receipt=args.receipt)
    except Exception as exc:
        print('Migration stopped:', type(exc).__name__, file=sys.stderr)
        return 2
    print(json.dumps(total, sort_keys=True))
    return int(bool(total['failed']))


if __name__ == '__main__':
    raise SystemExit(main())
