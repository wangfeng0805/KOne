"""A ticket links to the sender's exact analysis, even for repeated Story reads."""
from uuid import uuid4

from test_core import add_tester, client
from test_support import BASE, picture

from app.db import SessionLocal
from app.models import GenerationJob, User
from app.services.auth import create_token
from app.services.jobs import story_job


def author_with_jobs():
    with SessionLocal() as db:
        user = User(username="trace_" + uuid4().hex, password_hash="unused")
        add_tester(db, user)
        rows = [story_job(db, user.username, {
            "story": {"id": 4482, "title": "模拟通知"},
            "tasks": [], "sources": [], "attachment_ids": [],
        }) for _ in range(2)]
        bug = GenerationJob(id=uuid4().hex, title="BUG-999", owner=user.username,
                            status="tasks", state={"messages": [], "bug_id": 999})
        db.add(bug)
        db.commit()
        return {"Authorization": "Bearer " + create_token(user)}, rows[0].id, rows[1].id, bug.id


def test_feedback_keeps_exact_execution_on_list_and_reply(client):
    owner, first, second, _ = author_with_jobs()
    response = client.post(BASE, headers=owner, files=[picture()], data={
        "content": "通知失败场景遗漏", "job_id": second, "story_id": "999",
    })
    assert response.status_code == 200
    ticket = response.json()
    assert ticket["job_id"] == second and ticket["story_id"] == "4482"
    assert first not in response.text and "模拟通知" not in response.text
    assert ticket in client.get(BASE + "?scope=all", headers={}).json()["items"]
    assert ticket in client.get(BASE, headers=owner).json()["items"]
    reply = client.patch(f"{BASE}/{ticket['id']}", json={"status": "resolved", "reply": "已处理"}).json()
    assert reply["job_id"] == second and reply["story_id"] == "4482"
    assert reply in client.get(BASE, headers=owner).json()["items"]
    separate = client.post(BASE, headers=owner, data={"content": "独立意见"}).json()
    assert not separate.get("job_id") and not separate.get("story_id")
    assert separate in client.get(BASE, headers=owner).json()["items"]


def test_feedback_rejects_foreign_missing_and_non_story_jobs_atomically(client):
    owner, _, _, bug = author_with_jobs()
    other, foreign, _, _ = author_with_jobs()
    for job_id, code in ((foreign, 404), (uuid4().hex, 404), (bug, 422), ("x" * 33, 422)):
        response = client.post(BASE, headers=owner, files=[picture()],
                               data={"content": "越权检查", "job_id": job_id})
        assert response.status_code == code
    # The admin may read linked tickets but must not impersonate the author.
    assert client.post(BASE, data={"content": "管理员代提", "job_id": foreign}).status_code == 404
    assert client.get(BASE, headers=owner).json()["total"] == 0
    assert client.get(BASE, headers=other).json()["total"] == 0


def test_admin_sees_ticket_on_exact_execution_only(client):
    owner, first, second, _ = author_with_jobs()
    ticket = client.post(BASE, headers=owner, data={"content": "通知遗漏", "job_id": first}).json()
    trace = "/api/platform/traces/"
    assert client.get(trace + first, headers=owner).status_code == 403
    linked = client.get(trace + first).json()
    assert linked["job"]["tickets"] == 1
    assert [row["id"] for row in linked["feedback"]] == [ticket["id"]]
    sibling = client.get(trace + second).json()
    assert sibling["job"]["tickets"] == 0 and sibling["feedback"] == []


def test_result_rating_belongs_to_one_conversation(client):
    owner, first, second, _ = author_with_jobs()
    url = "/api/jobs/" + first
    before = client.get(url, headers=owner).json()
    assert before["rating"] == 0
    assert client.put(url+"/rating", json={"rating": 5}).status_code == 404
    for invalid in (-1, 6, True, "1", 2.5, None):
        assert client.put(url+"/rating", headers=owner, json={"rating":invalid}).status_code == 422
    for value in (5, 1, 0):
        saved = client.put(url+"/rating", headers=owner, json={"rating":value})
        assert saved.status_code == 200 and saved.json()["rating"] == value
        assert client.get(url, headers=owner).json() == {**before, "rating": value}
        scores = {r["id"]: r["rating"] for r in client.get("/api/jobs", headers=owner).json()}
        assert scores[first] == value and scores[second] == 0


def test_rating_comment_is_independent_private_and_scoped_to_job(client):
    owner, first, second, _ = author_with_jobs()
    url = "/api/jobs/" + first
    comment_url = url + "/rating"
    before = client.get(url, headers=owner).json()
    assert before["rating_comment"] == ""
    text = "遗漏失败场景\n期望覆盖重试"
    assert client.put(comment_url, json={"rating_comment": text}).status_code == 404
    for invalid in (None, 42, "x"*1001, "a\x00b"):
        assert client.put(comment_url, headers=owner, json={"rating_comment":invalid}).status_code == 422
    client.put(url+"/rating", headers=owner, json={"rating":2})
    saved = client.put(comment_url, headers=owner, json={"rating_comment":" "+text+" "})
    assert saved.json() == {"rating_comment":text}
    assert client.get(url, headers=owner).json() == {**before, "rating":2, "rating_comment":text}
    notes = {r["id"]:r["rating_comment"] for r in client.get("/api/jobs", headers=owner).json()}
    assert notes[first] == text and notes[second] == ""
    trace = "/api/platform/traces"
    with SessionLocal() as db:
        actor = db.get(GenerationJob, first).owner
    rows = client.get(trace, params={"actor":actor, "rating":"1-2"}).json()["items"]
    assert len(rows) == 1 and rows[0]["rating_comment"] == text
    assert client.get(trace+"/"+first).json()["job"]["rating_comment"] == text
    assert client.get(trace+"/"+second).json()["job"]["rating_comment"] == ""
    client.put(url+"/rating", headers=owner, json={"rating":0})
    assert client.get(url, headers=owner).json()["rating_comment"] == text
    for edit in ("新的评价", "  "):
        assert client.put(comment_url, headers=owner, json={"rating_comment":edit}).status_code == 200
        assert client.get(trace+"/"+first).json()["job"]["rating_comment"] == edit.strip()


def test_admin_filters_ratings_before_count_and_pagination(client, monkeypatch):
    from app.api import traces
    monkeypatch.setattr(traces, "PAGE", 1)
    owner, first, second, _ = author_with_jobs()
    with SessionLocal() as db:
        actor = db.get(GenerationJob, first).owner
    base = "/api/platform/traces"
    def search(rating, page=1):
        return client.get(base, params=dict(actor=actor, story_id="#4482", rating=rating, page=page))
    assert search("0").json()["total"] == 2
    for key, value in ((first, 2), (second, 4)):
        assert client.put(f"/api/jobs/{key}/rating", headers=owner, json={"rating":value}).status_code == 200
        assert client.get(base+"/"+key).json()["job"]["rating"] == value
    for rating, expected in (("", {first,second}), ("0",set()), ("2",{first}), ("3",set()),
                             ("2-4",{first,second}), ("1-2",{first}), ("4-5",{second})):
        data = search(rating).json()
        assert data["total"] == len(expected)
        items = data["items"] + search(rating, 2).json()["items"]
        assert {r["job_id"] for r in items} == expected
    for bad in ("6", "0-2", "3-1", "-1", "3.5"):
        assert search(bad).status_code == 422
    client.put(f"/api/jobs/{first}/rating", headers=owner, json={"rating":0})
    assert search("0").json()["items"][0]["job_id"] == first


def test_rating_upgrade_keeps_existing_jobs(monkeypatch):
    from sqlalchemy import create_engine
    from app import db as database
    engine = create_engine("sqlite://")
    monkeypatch.setattr(database, "engine", engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE generation_jobs (id TEXT PRIMARY KEY)")
        conn.exec_driver_sql("INSERT INTO generation_jobs VALUES ('old')")
    database.ensure_schema()
    with engine.begin() as conn:
        assert tuple(conn.exec_driver_sql("SELECT rating, rating_comment FROM generation_jobs").one()) == (0, "")
        conn.exec_driver_sql("UPDATE generation_jobs SET rating = 4, rating_comment = 'ok'")
    database.ensure_schema()
    with engine.begin() as conn:
        assert tuple(conn.exec_driver_sql("SELECT rating, rating_comment FROM generation_jobs").one()) == (4, "ok")
    engine.dispose()


def test_rating_images_private_atomic_and_scoped_to_conversation(client):
    owner, first, second, _ = author_with_jobs()
    other, *_ = author_with_jobs()
    job = f"/api/jobs/{first}"
    url = job + "/rating/images"
    before = client.get(job, headers=owner).json()
    assert before["rating_images"] == []
    files = [picture(), picture("WEBP")]
    for actor in (other, None):
        assert client.put(url, headers=actor, files=files).status_code == 404
    client.put(job+"/rating", headers=owner, json={"rating":2})
    response = client.put(url, headers=owner, data={"rating_comment":" 缺少异常提示 "}, files=files)
    assert response.status_code == 200
    ids = response.json()["rating_images"]
    assert len(ids) == 2
    assert client.get(job, headers=owner).json() == {
        **before, "rating":2, "rating_comment":"缺少异常提示", "rating_images":ids}
    rows = {r["id"]:r for r in client.get("/api/jobs", headers=owner).json()}
    assert rows[first]["rating_images"] == ids and not rows[second]["rating_images"]
    trace = "/api/platform/traces"
    with SessionLocal() as db:
        actor = db.get(GenerationJob, first).owner
    assert client.get(trace, params={"actor":actor, "rating":"2"}).json()["items"][0]["rating_images"] == ids
    assert client.get(trace+"/"+first).json()["job"]["rating_images"] == ids
    assert not client.get(trace+"/"+second).json()["job"]["rating_images"]
    for key, (_, (_, data, mime)) in zip(ids, files):
        path = f"{url}/{key}"
        assert client.get(path, headers=other).status_code == 404
        assert client.get(path, headers={"Authorization":""}).status_code == 401
        assert client.get(path.replace(first, second)).status_code == 404
        for reader in (owner, None):
            image = client.get(path, headers=reader)
            assert image.content == data and image.headers["content-type"] == mime
            assert "no-store" in image.headers["cache-control"]
            assert image.headers["x-content-type-options"] == "nosniff"
    invalid = ("images", ("fake.png", b"invalid", "image/png"))
    for batch, status in (([picture(), invalid],422), ([picture()]*5,422),
                          ([("images", ("large.jpg", b"x"*(5*1024**2+1), "image/jpeg"))],413)):
        res = client.put(url, headers=owner, files=batch,
                         data={"removed":ids[0],"rating_comment":"不可覆盖"})
        assert res.status_code == status
    assert client.put(url.replace(first, second), headers=owner, data={"removed":ids[0]}).status_code == 409
    saved = client.get(job, headers=owner).json()
    assert saved["rating_images"] == ids and saved["rating_comment"] == "缺少异常提示"
    saved = client.put(url, headers=owner, data={"removed":ids[0]}, files=[picture("JPEG")]).json()
    assert len(saved["rating_images"]) == 2 and saved["rating_images"][0] == ids[1]
    assert client.get(f"{url}/{ids[0]}").status_code == 404
    client.put(job+"/rating", headers=owner, json={"rating":0})
    assert client.get(job, headers=owner).json()["rating_comment"] == "缺少异常提示"
    assert client.put(url, headers=owner, data={"removed":saved["rating_images"],"clear_comment":"true"}).json() == {
        "rating_images":[], "rating_comment":""}
    assert client.get(job, headers=owner).json() == before
    image_only = client.put(url, headers=owner, files=[picture()]).json()
    assert len(image_only["rating_images"]) == 1 and image_only["rating_comment"] == ""
    with SessionLocal() as db:
        from app.models import RatingImage
        db.delete(db.get(GenerationJob, first))
        db.commit()
        assert not db.query(RatingImage).filter_by(job_id=first).count()
