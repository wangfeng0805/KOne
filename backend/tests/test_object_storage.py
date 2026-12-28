"""Transaction and configuration checks use only fake buckets and temporary databases."""
from io import BytesIO

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

from app import db as database
from app.config import settings
from app.models import FeaturePrdImage, RatingImage, SupportImage
from app.services import object_storage as storage


class Bucket:
    def __init__(self):
        self.objects = {}
        self.offline = False

    def put_object(self, *, Key, Body, **opts):
        assert opts['Bucket'] == 'test-bucket' and opts['ContentType'] == 'image/png'
        if self.offline:
            raise OSError('secret-should-not-leak')
        self.objects[Key] = Body

    def get_object(self, *, Key, Bucket):
        raw = self.objects[Key]
        return dict(Body=BytesIO(raw), ContentLength=len(raw))

    def delete_object(self, *, Key, Bucket):
        if self.offline:
            raise OSError('secret-should-not-leak')
        self.objects.pop(Key, None)


@pytest.fixture
def bucket(monkeypatch):
    fake = Bucket()
    monkeypatch.setattr(settings, 'OBJECT_STORAGE_BACKEND', 's3')
    monkeypatch.setattr(settings, 'OBJECT_STORAGE_BUCKET', 'test-bucket')
    monkeypatch.setattr(storage, '_client', lambda: fake)
    return fake


@pytest.fixture
def db():
    engine = create_engine('sqlite://')
    database.Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def image(model=FeaturePrdImage):
    return model(media_type='image/png', data=b'example')


def test_default_is_database_and_incomplete_backend_never_uses_host_credentials(db):
    assert settings.OBJECT_STORAGE_BACKEND == 'database'
    row = storage.store(db, image())
    assert not row.object_key and storage.read(row) == b'example'
    with pytest.raises(ValueError):
        storage.make_client(endpoint='http://example.test', bucket='data', access_key='a',
                            secret_key='b', region='garage', addressing_style='path')
    with pytest.raises(ValueError):
        storage.make_client(endpoint='https://example.test', bucket='data', access_key='',
                            secret_key='', region='garage', addressing_style='path')


@pytest.mark.parametrize('model', [FeaturePrdImage, RatingImage, SupportImage])
def test_readback_requires_exact_digest_and_never_falls_back(db, bucket, model, monkeypatch):
    assert storage.read(image(model)) == b'example'
    one, two = [storage.store(db, image(model)) for _ in range(2)]
    db.commit()
    assert one.object_key != two.object_key and one.data == b''
    assert storage.read(one) == b'example'
    bucket.objects[one.object_key] = b'corrupt'
    with pytest.raises(HTTPException) as error:
        storage.read(one)
    assert error.value.status_code == 503
    monkeypatch.setattr(settings, 'OBJECT_STORAGE_BACKEND', 'database')
    with pytest.raises(HTTPException):
        storage.read(two)


def test_commit_rollback_and_session_close(db, bucket):
    original = storage.store(db, image()).object_key
    db.commit()
    for discard in [db.rollback, db.close]:
        storage.store(db, image())
        storage.retire(db, [original, None])
        assert len(bucket.objects) == 2
        discard()
        assert set(bucket.objects) == {original}
    storage.retire(db, [original])
    assert original in bucket.objects
    db.commit()
    assert not bucket.objects


def test_savepoint_only_discards_its_own_uploads(db, bucket):
    original = storage.store(db, image()).object_key
    savepoint = db.begin_nested()
    storage.store(db, image())
    storage.retire(db, [original])
    savepoint.rollback()
    assert set(bucket.objects) == {original}
    with db.begin_nested():
        storage.store(db, image())
    db.rollback()
    assert not bucket.objects


def test_unavailable_bucket_fails_closed_and_does_not_expose_credentials(db, bucket, caplog):
    bucket.offline = True
    with pytest.raises(HTTPException) as error:
        storage.store(db, image())
    assert error.value.status_code == 503
    assert 'secret-should-not-leak' not in str(error.value) + caplog.text


def test_existing_blob_columns_survive_schema_upgrade(tmp_path, monkeypatch):
    engine = create_engine('sqlite:///' + str(tmp_path / 'old.db'))
    monkeypatch.setattr(database, 'engine', engine)
    tables = ('feature_prd_images', 'support_images', 'rating_images')
    with engine.begin() as conn:
        for table in tables:
            conn.execute(text(f'CREATE TABLE {table} (id INTEGER PRIMARY KEY, data BLOB NOT NULL)'))
            conn.execute(text(f'INSERT INTO {table} VALUES(1, :blob)'), {'blob': b'old'})
    database.ensure_schema()
    database.ensure_schema()
    with engine.connect() as conn:
        for table in tables:
            assert 'object_key' in {col['name'] for col in inspect(engine).get_columns(table)}
            assert conn.execute(text(f'SELECT data,object_key FROM {table}')).one() == (b'old', None)
    engine.dispose()


@pytest.mark.parametrize('action', ['rollback', 'delete'])
def test_failed_cleanup_retried_only_on_original_store(db, bucket, monkeypatch, action):
    from app.models.core import PendingImageDelete

    key = storage.store(db, image()).object_key
    if action == 'delete':
        db.commit()
        storage.retire(db, [key])
    bucket.offline = True
    if action == 'delete':
        db.commit()
    else:
        db.rollback()
    assert db.query(PendingImageDelete).count() == 1
    assert key in bucket.objects
    bucket.offline = False
    monkeypatch.setattr(settings, 'OBJECT_STORAGE_BUCKET', 'different')
    storage.retry_deletes(db.get_bind())
    assert key in bucket.objects
    monkeypatch.setattr(settings, 'OBJECT_STORAGE_BUCKET', 'test-bucket')
    storage.retry_deletes(db.get_bind())
    assert not bucket.objects and not db.query(PendingImageDelete).count()


def test_untrusted_key_and_oversized_response_are_rejected_before_reading(bucket):
    with pytest.raises(ValueError):
        storage.read_bytes(bucket, 'test-bucket', 'another-path')
    key = 'kone/v1/prd/' + '1' * 32 + '-' + '2' * 64
    body = BytesIO(b'too big')
    bucket.get_object = lambda **kw: {'Body': body, 'ContentLength': 32 * 1024**2 + 1}
    with pytest.raises(ValueError):
        storage.read_bytes(bucket, 'test-bucket', key)
    assert body.closed
