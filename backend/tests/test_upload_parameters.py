from io import BytesIO
import pytest
from fastapi import HTTPException, UploadFile
from test_core import client
from app.services.uploads import read_upload


def test_config_and_upload_boundaries(client):
    assert client.get('/api/system-parameters').json()['max_upload_mb'] == 10
    assert client.put('/api/system-parameters', json={'max_upload_mb':0}).status_code == 422
    assert client.put('/api/system-parameters', json={'max_upload_mb':1}).status_code == 200
    try:
        assert len(read_upload(UploadFile(BytesIO(b'x' * 1048576)))) == 1048576
        with pytest.raises(HTTPException) as error:
            read_upload(UploadFile(BytesIO(b'x' * 1048577)))
        assert error.value.status_code == 413
        assert client.get('/api/system-parameters', headers={'Authorization':'Bearer invalid'}).status_code == 401
        client.post('/api/users', json={'username':'upload_member','password':'testing123','display_name':'Member','role':'member','jobs':['QA']})
        token = client.post('/api/auth/login', json={'username':'upload_member','password':'testing123'}).json()['token']
        headers={'Authorization':f'Bearer {token}'}
        assert client.get('/api/system-parameters',headers=headers).status_code == 403
        assert client.put('/api/system-parameters',headers=headers,json={'max_upload_mb':20}).status_code == 403
    finally:
        client.put('/api/system-parameters', json={'max_upload_mb':10})
