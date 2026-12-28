"""Only private in-memory buckets and synthetic fixtures are used."""
from datetime import datetime, timezone
from io import BytesIO

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

from app import db as database
from app.config import settings
from app.models import ArchiveDocument, Attachment, SupportImage
from app.services import object_storage as storage


@pytest.fixture
def service(tmp_path, monkeypatch):
    class Bucket:
        objects = {}
        corrupt = False

        def put_object(self, *, Key, Body, **kwargs):
            assert Key not in self.objects
            self.objects[Key] = Body

        def get_object(self, *, Key, **kwargs):
            data = self.objects[Key]
            return dict(Body=BytesIO(b'bad' if self.corrupt else data), ContentLength=len(data))

        def delete_object(self, *, Key, **kwargs):
            self.objects.pop(Key, None)

    client = Bucket()
    monkeypatch.setattr(storage, '_client', lambda: client)
    monkeypatch.setattr(settings, 'OBJECT_STORAGE_BACKEND', 's3')
    monkeypatch.setattr(settings, 'OBJECT_STORAGE_BUCKET', 'fixture')
    engine = create_engine('sqlite:///' + str(tmp_path / 'test.db'))
    database.Base.metadata.create_all(engine)
    doc = tmp_path / 'note.md'
    doc.write_bytes(b'![one](./image.png) ![again](image.png?x=y) ![missing](a.jpg)')
    (tmp_path / 'image.png').write_bytes(b'img')
    with Session(engine) as db:
        db.add(ArchiveDocument(id=1, source_key='fixture', library_id=1, title='A',
                               local_path=str(doc), body_text=doc.read_text(), imported_at=datetime.now(timezone.utc)))
        db.add(Attachment(id=1, filename='a.md', stored_path=str(doc), size=doc.stat().st_size, uploaded_by='test'))
        db.add(SupportImage(id=1, ticket_id=1, data=b'old', media_type='image/png'))
        db.commit()
    yield engine, client
    engine.dispose()


def test_sync_preserves_file_identity_and_rolls_back_changes(service, tmp_path):
    engine, client = service
    with Session(engine) as db:
        doc, att = db.get(ArchiveDocument, 1), db.get(Attachment, 1)
        storage.store_attachment(db, att, b'new')
        storage.sync_archive(db, doc, original=('doc.pdf', b'source', 'application/pdf'))
        db.commit()
        assert set(doc.object_manifest) == {'', 'image.png', ':upload'}
        assert storage.read_attachment(att) == b'new'
        assert storage.read_file(doc.object_manifest[':upload']['key']) == b'source'
        saved = client.objects.copy()
        (tmp_path / 'image.png').write_bytes(b'updated')
        storage.sync_archive(db, doc)
        assert len(client.objects) == len(saved) + 1
        db.rollback()
        assert client.objects == saved
        storage.sync_archive(db, doc)
        db.delete(att)
        db.commit()
        assert len(client.objects) == 3 and b'updated' in client.objects.values()
        assert b'source' in client.objects.values()
        client.corrupt = True
        with pytest.raises(HTTPException, match='503'):
            storage.read_file(doc.object_manifest['']['key'])


def test_additive_schema(tmp_path, monkeypatch):
    engine = create_engine('sqlite:///' + str(tmp_path / 'legacy.db'))
    monkeypatch.setattr(database, 'engine', engine)
    with engine.begin() as conn:
        conn.execute(text('CREATE TABLE attachments (id INTEGER PRIMARY KEY, stored_path TEXT)'))
        conn.execute(text('CREATE TABLE archive_documents (id INTEGER PRIMARY KEY, local_path TEXT)'))
    database.ensure_schema()
    database.ensure_schema()
    assert 'object_key' in {c['name'] for c in inspect(engine).get_columns('attachments')}
    assert 'object_manifest' in {c['name'] for c in inspect(engine).get_columns('archive_documents')}


def test_migrate_verify_repeat_and_detect_corrupt_or_changed_bytes(service, tmp_path):
    from scripts.migrate_legacy_objects import run
    engine, client = service

    def execute(mode):
        return run(engine, mode, [tmp_path], tmp_path / (mode + str(len(list(tmp_path.glob('*.jsonl')))) + '.jsonl'), workers=2)

    assert execute('inventory')['objects'] == 4 and not client.objects
    result = execute('copy')
    assert result['copied'] == 4 and result['missing_refs'] == 1 and len(client.objects) == 4
    with Session(engine) as db:
        old = db.get(SupportImage, 1)
        assert old.data == b'old' and storage.read(old) == b'old'
        assert db.get(Attachment, 1).uploaded_by == 'test'
        assert db.get(ArchiveDocument, 1).local_path == str(tmp_path / 'note.md')
        assert storage.read_file(db.get(ArchiveDocument, 1).object_manifest['image.png']['key']) == b'img'
    assert execute('copy')['copied'] == 0 and len(client.objects) == 4
    assert execute('verify')['verified'] == 4
    (tmp_path / 'image.png').write_bytes(b'changed')
    assert execute('verify')['failed'] == 1
    client.corrupt = True
    assert execute('verify')['failed'] == 3


def test_unsuccessful_readback_no_switch_and_originals_intact(service, tmp_path):
    from scripts.migrate_legacy_objects import run
    engine, client = service
    client.corrupt = True
    result = run(engine, 'copy', [tmp_path], tmp_path / 'bad.jsonl', workers=1)
    assert result['failed'] == 3 and not client.objects
    with Session(engine) as db:
        assert not db.get(SupportImage, 1).object_key and not db.get(Attachment, 1).object_key
        assert not db.get(ArchiveDocument, 1).object_manifest
        assert (tmp_path / 'image.png').read_bytes() == b'img'


def test_reject_file_outside_explicit_roots(service, tmp_path):
    from scripts.migrate_legacy_objects import run
    engine, client = service
    result = run(engine, 'copy', [tmp_path / 'other'], tmp_path / 'limits.jsonl', workers=1)
    assert result['failed'] == 2
    assert list(client.objects.values()) == [b'old']


def test_migrated_references_also_participate_in_cross_bucket_transfer(service, tmp_path, capsys):
    from scripts.migrate_legacy_objects import run
    from scripts.migrate_objects import _inventory, _references
    engine, client = service
    run(engine, 'copy', [tmp_path], tmp_path / 'objects.jsonl', workers=1)
    _inventory(engine)
    assert 'total=4' in capsys.readouterr().out
    refs = list(_references(engine, 1))
    assert {r[0] for r in refs} == {'archive', 'asset', 'attachment', 'support'}
    assert {r[2] for r in refs} == set(client.objects)
    assert all(r[3] for r in refs)


def test_receipt_verification_ignores_new_native_files_but_flags_changes(service, tmp_path):
    from scripts.migrate_legacy_objects import run
    engine, client = service
    receipt = tmp_path / 'copied.jsonl'
    run(engine, 'copy', [tmp_path], receipt)
    with Session(engine) as db:
        db.add(storage.store_attachment(db, Attachment(filename='new', stored_path='not-local', size=3), b'new'))
        db.commit()
    result = run(engine, 'verify', [tmp_path], tmp_path / 'check1.jsonl', receipt=receipt)
    assert result['verified'] == 4 and not result['failed']
    with Session(engine) as db:
        db.delete(db.get(Attachment, 1))
        db.commit()
    result = run(engine, 'verify', [tmp_path], tmp_path / 'check2.jsonl', receipt=receipt)
    assert result['verified'] == 3 and result['failed'] == 1
