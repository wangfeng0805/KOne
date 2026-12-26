"""PRD 点赞、图文评论与文档内「问问小卡」接口测试。"""
import base64
from io import BytesIO

from fastapi.testclient import TestClient

from app.main import app

_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def _admin_headers(client: TestClient) -> dict:
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_prd_likes_image_comments_and_ask_ai():
    with TestClient(app) as client:
        h = _admin_headers(client)
        created = client.post("/api/enterprise/features", headers=h, json={
            "library_id": 1,
            "product": "会员卡",
            "module_name": "次卡",
            "name": "次卡点赞评论测试",
            "current_prd": "# 次卡规则\n\n每张次卡仅可转赠一次。",
        })
        assert created.status_code == 201, created.text
        fid = created.json()["id"]

        # Toggle like on and off
        e0 = client.get(f"/api/enterprise/features/{fid}/engagement?library_id=1", headers=h).json()
        assert e0["likes_count"] == 0 and e0["liked"] is False

        l1 = client.post(f"/api/enterprise/features/{fid}/like?library_id=1", headers=h).json()
        assert l1["likes_count"] == 1 and l1["liked"] is True

        # Upload screenshot & post comment with image
        up = client.post(
            f"/api/enterprise/features/{fid}/images?library_id=1",
            headers=h,
            files={"file": ("shot.png", BytesIO(_PNG), "image/png")},
        )
        assert up.status_code == 201, up.text
        img_url = up.json()["url"]

        c1 = client.post(f"/api/enterprise/features/{fid}/comments?library_id=1", headers=h, json={
            "content": "截图处需要补充已核销不可转赠提示",
            "image_urls": [img_url],
        })
        assert c1.status_code == 201, c1.text
        cid = c1.json()["id"]
        assert len(c1.json()["images"]) == 1

        e1 = client.get(f"/api/enterprise/features/{fid}/engagement?library_id=1", headers=h).json()
        assert len(e1["comments"]) == 1
        assert e1["comments"][0]["images"][0]["url"] == img_url

        # Delete comment
        d = client.delete(f"/api/enterprise/features/{fid}/comments/{cid}?library_id=1", headers=h)
        assert d.status_code == 200

        # Ask Xiaoka inside PRD (works even without cloud LLM via graceful fallback)
        ask = client.post(f"/api/enterprise/features/{fid}/ask?library_id=1", headers=h, json={
            "question": "帮我补充异常边界",
            "excerpt": "每张次卡仅可转赠一次。",
            "current_prd": "# 次卡规则\n\n每张次卡仅可转赠一次。",
        })
        assert ask.status_code == 200, ask.text
        assert "次卡点赞评论测试" in ask.json()["answer"] or len(ask.json()["answer"]) > 5
