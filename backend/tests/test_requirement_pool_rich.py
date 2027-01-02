from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from app.services import auth as auth_svc


PNG_1X1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


class _FakeZentao:
    payload = PNG_1X1

    def __init__(self, base_url: str):
        self.base_url = base_url
        self.session_param = {"zentaosid": "fake"}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def download_file(self, file_id: int, *, max_bytes=None):
        return self.payload if file_id == 34223 else None

    def _download(self, path: str, params: dict, max_bytes=None):
        return None


def _login(client: TestClient, username: str, password: str) -> dict:
    resp = client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['token']}"}


def test_requirement_pool_image_proxy_auth_and_validation(monkeypatch):
    monkeypatch.setattr("app.config.settings.ZENTAO_BASE_URL", "https://zentao.example.test/")
    with TestClient(app) as client:
        admin_h = _login(client, "admin", "admin123")
        # Create a QA member without download permission
        res = client.post("/api/users", headers=admin_h, json={
            "username": "qa_no_dl_img", "password": "pw-img-1234", "jobs": ["QA"],
        })
        assert res.status_code in (200, 201), res.text
        qa_h = _login(client, "qa_no_dl_img", "pw-img-1234")

        with patch("app.services.zentao.ZentaoClient", _FakeZentao):
            # QA without download grant is blocked (403)
            r_forbid = client.get("/api/platform/requirement-pool/image?file_id=34223", headers=qa_h)
            assert r_forbid.status_code == 403

            # Admin succeeds and gets image/png + nosniff
            _FakeZentao.payload = PNG_1X1
            r_ok = client.get("/api/platform/requirement-pool/image?file_id=34223", headers=admin_h)
            assert r_ok.status_code == 200
            assert r_ok.headers["content-type"] == "image/png"
            assert r_ok.headers["x-content-type-options"] == "nosniff"
            assert r_ok.content == PNG_1X1

            # Missing file -> 404
            r_404 = client.get("/api/platform/requirement-pool/image?file_id=99999", headers=admin_h)
            assert r_404.status_code == 404

            # Non-image payload -> 415
            _FakeZentao.payload = b"<html>not an image</html>"
            r_415 = client.get("/api/platform/requirement-pool/image?file_id=34223", headers=admin_h)
            assert r_415.status_code == 415
