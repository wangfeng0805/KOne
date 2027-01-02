"""Personal workspace: visible sources, immutable fork boundaries and rolling windows."""

from datetime import datetime, timedelta, timezone

from app.db import SessionLocal
from app.models import GenerationJob, Library
from test_core import client  # noqa: F401 - pytest fixture
from test_home_shelf import account

BASE = "/api/home/contexts"
LIB = "?library_id=1"


def post(c, suffix="", **body):
    res = c.post(BASE + suffix + LIB, json=body)
    assert res.is_success, res.text
    return res.json()


def ask(c, **history):
    r = c.post("/api/home/assistant", json=dict(question="我的需求现在的研发进展如何了", history=history))
    assert r.is_success, r.text
    return r.json()["thread"]


def test_context_resume_and_fork(client):
    folder = post(client, "/folders", name="转赠回归", knowledge="需检查双方卡包")
    assert (
        client.post(BASE + "/folders" + LIB, json=dict(name="无权限", project_id=99999999)).status_code == 404
    )
    original = ask(client, folder_id=folder["id"])
    key = "/" + original["key"]
    url = BASE + key + LIB
    detail = client.get(url).json()
    assert detail["context"]["intent"] == "progress" and len(detail["turns"]) == 2
    method = "核对转赠前后的可用次数"
    changes = dict(
        method=method,
        next_step="核对日志",
        progress="待复测",
        version="V8.6",
        pinned=True,
        revision=detail["revision"],
    )
    saved = client.put(url, json=changes).json()
    assert client.put(url, json=changes).status_code == 409
    assert client.delete(BASE + f"/folders/{folder['id']}" + LIB + "&revision=1").status_code == 409
    found = client.get(BASE + LIB + "&q=v8.6&scope=pinned").json()
    assert found["total"] == 1 and found["items"][0]["key"] == original["key"]
    assert "turns" not in found["items"][0]
    resumed = post(client, key + "/resume", revision=saved["revision"])
    assert resumed["progress"] == "待复测" and resumed["context"] == detail["context"]
    fork = post(
        client,
        key + "/fork",
        revision=resumed["revision"],
        title="新回归",
        draft="查新版",
        method=method,
        folder_id=folder["id"],
    )
    assert fork["key"] != original["key"] and fork["source_key"] == original["key"]
    assert not any(fork[k] for k in ["turns", "progress", "context", "next_step", "pinned", "version"])
    assert fork["draft"] == "查新版" and fork["method"] == method
    assert len(client.get(url).json()["turns"]) == 2
    ask(client, key=fork["key"], revision=fork["revision"], folder_id=folder["id"])
    assert (
        client.post(
            "/api/home/assistant",
            json=dict(question="查进度", history=dict(key=fork["key"], revision=fork["revision"])),
        ).status_code
        == 409
    )
    other, _ = account(client, "context_guest", "QA")
    assert client.get(url, headers=other).status_code == 404
    assert client.get(BASE + LIB, headers=other).json()["folders"] == []
    assert (
        client.post(
            BASE + key + "/resume" + LIB, json=dict(revision=resumed["revision"]), headers=other
        ).status_code
        == 404
    )
    assert client.delete(url + "&revision=" + str(resumed["revision"])).is_success
    assert client.get(url).status_code == 404


def test_age_cannot_be_reset_by_pin(client):
    from app.api.home_context import HomeTask, prune_history

    task = ask(client)
    url = BASE + "/" + task["key"]

    def age(days):
        with SessionLocal() as db:
            row = db.get(HomeTask, int(task["key"].split(":")[1]))
            row.updated = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)
            db.commit()

    age(181)
    assert task["key"] not in [x["key"] for x in client.get(BASE + LIB).json()["items"]]
    info = client.get(url + LIB).json()
    assert info["turns"] and not info["archived"]
    age(366)
    info = client.get(url + LIB).json()
    pinned = client.put(url + LIB, json=dict(revision=info["revision"], pinned=True)).json()
    assert pinned["archived"] and not pinned["turns"] and not pinned["context"]
    assert client.post(url + "/resume" + LIB, json=dict(revision=pinned["revision"])).status_code == 409
    prune_history()
    with SessionLocal() as db:
        assert not db.get(HomeTask, int(task["key"].split(":")[1])).turns


def test_existing_sources_and_library_isolation(client):
    with SessionLocal() as db:
        lib = Library(name="侧栏独立测试库")
        db.add(lib)
        db.flush()
        other = "?library_id=" + str(lib.id)
        db.add(
            GenerationJob(
                id="oldjob",
                title="会员卡转赠",
                owner="admin",
                status="done",
                state={"library_id": lib.id, "secret": "hidden"},
            )
        )
        db.commit()
    key = "/job:oldjob"
    assert client.get(BASE + key + LIB).status_code == 404
    job = client.get(BASE + key + other)
    assert job.is_success and "hidden" not in job.text
    assert client.put(BASE + key + other, json=dict(pinned=True, revision=0)).json()["pinned"]
    assert client.delete(BASE + key + other + "&revision=1").status_code in (403, 409, 422)
    item = client.post(
        "/api/home/items", json=dict(kind="product", title="旧问题", text="转赠以后可以退吗")
    ).json()
    path = BASE + "/item:" + str(item["id"])
    assert client.get(path + other).status_code == 404
    assert client.post(path + "/resume" + LIB, json=dict(revision=0)).json()["draft"] == item["text"]
    assert client.delete(path + LIB + "&revision=1").is_success
    assert client.get("/api/home/items/" + str(item["id"])).status_code == 404


def test_draft_becomes_a_source_without_duplicate_or_inheriting_results(client):
    folder = post(client, "/folders", name="新任务归类")
    original = ask(client)
    draft = post(
        client,
        "/" + original["key"] + "/fork",
        revision=original["revision"],
        title="新版回归",
        draft="检查新需求",
        folder_id=folder["id"],
        method="先检查权限",
    )
    with SessionLocal() as db:
        db.add(
            GenerationJob(id="freshjob", title="新故事", owner="admin", status="tasks", state={"library_id": 1})
        )
        db.add(
            GenerationJob(
                id="revokedjob",
                title="已失权的评审",
                owner="admin",
                status="tasks",
                state={"library_id": 1, "delivery_review": {"project_id": 111}},
            )
        )
        db.commit()
    assert client.get(BASE + "/job:revokedjob" + LIB).status_code == 404
    ref = dict(key=draft["key"], revision=draft["revision"], folder_id=draft["folder_id"])
    attached = post(client, "/job:freshjob/attach", **ref)
    assert attached["kind"] == "job" and attached["method"] == draft["method"]
    assert attached["source_key"] == original["key"] and not attached["turns"] and not attached["draft"]
    assert client.get(BASE + "/" + draft["key"] + LIB).status_code == 404
    assert client.get(BASE + LIB + "&folder_id=" + str(folder["id"])).json()["total"] == 1
    assert client.get(BASE + "/" + original["key"] + LIB).json()["turns"]
    item = client.post("/api/home/items", json=dict(kind="product", title="产品", text="问规则")).json()
    added = post(client, "/item:" + str(item["id"]) + "/attach", folder_id=folder["id"])
    assert added["folder_id"] == folder["id"] and added["draft"] == "问规则"


def test_retention_rechecks_sources_and_masks_secrets(client, monkeypatch):
    from app.api.home_context import prune_history
    from app.models.platform import HomeItem
    from app.services import context_policy
    from app.services import workspace_assistant as desk

    question = "查产品规则 token=not-for-history"
    item = client.post("/api/home/items", json=dict(kind="product", title=question, text=question)).json()
    key = "/item:" + str(item["id"])
    assert "not-for-history" not in client.get(BASE + key + LIB).text
    with SessionLocal() as db:
        source = db.get(HomeItem, item["id"])
        source.updated = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=300)
        db.commit()
    monkeypatch.setattr(
        context_policy,
        "get_policy",
        lambda db: dict(active_days=100, history_days=200, experience_days=0, knowledge_days=0),
    )
    prune_history()
    monkeypatch.undo()
    assert client.get(BASE + key + LIB).json()["archived"]
    with SessionLocal() as db:
        assert not db.get(HomeItem, item["id"]).text

    monkeypatch.setattr(
        desk, "prd", lambda *a: dict(answer="匹配 1 份", items=[dict(title="仅本人可访问的文档")])
    )
    result = client.post("/api/home/assistant", json=dict(question="我要写 PRD", history={})).json()
    assert "仅本人可访问的文档" not in client.get(BASE + "/" + result["thread"]["key"] + LIB).text


def test_knowledge_expiry_does_not_destroy_project_notes(client, monkeypatch):
    from app.api.home_context import HomeFolder
    from app.services import context_policy

    folder = post(client, "/folders", name="归档后查阅", knowledge="退票按原渠道")
    with SessionLocal() as db:
        db.get(HomeFolder, folder["id"]).knowledge_updated = datetime.now(timezone.utc).replace(
            tzinfo=None
        ) - timedelta(days=800)
        db.commit()
    policy = dict(active_days=180, history_days=365, knowledge_days=365, experience_days=0)
    monkeypatch.setattr(context_policy, "get_policy", lambda db: policy)

    def view():
        return next(f for f in client.get(BASE + LIB).json()["folders"] if f["id"] == folder["id"])

    old = view()
    assert not old["knowledge_active"] and old["knowledge"] == folder["knowledge"]
    renamed = client.put(
        BASE + "/folders/" + str(old["id"]) + LIB,
        json=dict(revision=old["revision"], knowledge=old["knowledge"], name="归档后仍可查看"),
    ).json()
    assert renamed["knowledge"] == old["knowledge"] and not renamed["knowledge_active"]
    policy["knowledge_days"] = 0
    assert view()["knowledge_active"]


def test_cross_library_query_and_revoked_delivery_role(client):
    from app.services.delivery import Entry, Project

    member, uid = account(client, "context_analyst", "QA")
    with SessionLocal() as db:
        other = Library(name="研发需求跨库测试")
        db.add(other)
        db.flush()
        for lib in (1, other.id):
            project = Project(
                product="侧栏产品",
                title="团队" + str(lib),
                settings=dict(
                    roles={str(uid): ["测试"]},
                    pm=uid,
                    modules=["测试"],
                    shared=0,
                    project_status="进行中",
                    library_id=lib,
                ),
            )
            db.add(project)
            db.flush()
            db.add(
                Entry(
                    project_id=project.id,
                    kind="stories",
                    fields=dict(
                        title=f"专属需求{lib}",
                        status="开发中",
                        creator=uid,
                        assignee=uid,
                        module="测试",
                        priority=2,
                    ),
                )
            )
            if lib == 1:
                allowed = project.id
        db.commit()
    response = client.post("/api/home/assistant", headers=member, json=dict(question="查研发进度", history={}))
    assert response.is_success, response.text
    assert "专属需求1" in response.text and f"专属需求{other.id}" not in response.text
    result = response.json()["thread"]
    url = BASE + "/" + result["key"]
    with SessionLocal() as db:
        project = db.get(Project, allowed)
        project.settings = dict(project.settings, roles={})
        db.commit()
    assert client.get(url + LIB, headers=member).status_code == 404
    assert (
        client.post(url + "/resume" + LIB, headers=member, json={"revision": result["revision"]}).status_code
        == 404
    )
    assert not client.get(BASE + LIB, headers=member).json()["items"]


def _add_tasks(fid, *rows):
    from app.api.home_context import HomeFolder, HomeTask

    with SessionLocal() as db:
        folder = db.get(HomeFolder, fid)
        tasks = [
            HomeTask(owner_id=folder.owner_id, library_id=folder.library_id, folder_id=fid, **row)
            for row in rows
        ]
        db.add_all(tasks)
        db.commit()
        return [f"task:{task.id}" for task in tasks]


def test_recent_is_one_rolling_year_or_shorter_full_history(client, monkeypatch):
    from app.api import home_context

    clock = datetime(2027, 1, 2, 12)
    monkeypatch.setattr(home_context, "now", lambda: clock)
    policy = dict(active_days=180, history_days=730, knowledge_days=0, experience_days=0)
    monkeypatch.setattr(home_context.context_policy, "get_policy", lambda db: policy)
    fid = post(client, "/folders", name="近一年分组")["id"]
    boundary = clock - timedelta(days=365)
    _add_tasks(
        fid,
        dict(title="年内最新", updated=clock, turns=[{"text": "私有正文"}]),
        dict(title="年内较早", updated=clock - timedelta(days=181)),
        dict(title="刚好一年", updated=boundary, pinned=True, version="V731"),
        dict(title="超过一年", updated=boundary - timedelta(microseconds=1), pinned=True, version="V731"),
        dict(title="已清理", updated=clock, pruned=True),
        dict(title="已失权", updated=clock, project_ids=[99999999]),
    )
    url = BASE + LIB + f"&folder_id={fid}"
    recent = client.get(url + "&scope=recent")
    assert [i["title"] for i in recent.json()["items"]] == ["刚好一年", "年内最新", "年内较早"]
    assert "私有正文" not in recent.text and "turns" not in recent.text
    assert client.get(BASE + LIB + "&scope=recent&q=v731").json()["total"] == 1
    assert client.get(url + "&scope=recent&q=v731").json()["total"] == 1
    assert client.get(url + "&scope=all").json()["total"] == 5
    policy["history_days"] = 181
    assert client.get(url + "&scope=recent").json()["total"] == 2
    policy["history_days"] = 180
    assert client.get(url + "&scope=recent").json()["total"] == 1


def test_recent_cursor_follows_visible_key_with_newer_insert_and_rejects_stale_anchor(client):
    from app.api.home_context import HomeTask, now

    fid = post(client, "/folders", name="下拉加载")["id"]
    stamp = now().replace(microsecond=0) - timedelta(days=1)
    keys = _add_tasks(fid, *(dict(title="批次", updated=stamp) for _ in range(4)))
    expected = sorted(keys, reverse=True)
    url = BASE + LIB + f"&scope=recent&folder_id={fid}&page_size=2"
    first = client.get(url).json()
    assert first["has_more"] and [i["key"] for i in first["items"]] == expected[:2]
    assert [i["key"] for i in client.get(url + "&page=2").json()["items"]] == expected[2:]
    _add_tasks(fid, dict(title="插入新任务", updated=stamp + timedelta(microseconds=1)))
    next_url = url + "&after=" + expected[1]
    second = client.get(next_url).json()
    assert not second["has_more"] and [i["key"] for i in second["items"]] == expected[2:]
    assert second["total"] == 5
    assert client.get(next_url + "&q=插入").status_code == 409
    assert client.get(url + "&after=task:99999999").status_code == 409
    with SessionLocal() as db:
        db.get(HomeTask, int(expected[1].split(":")[1])).project_ids = [99999999]
        db.commit()
    assert client.get(next_url).status_code == 409


def test_delete_folder_detaches_only_authorized_expired_members_after_confirmation(client, monkeypatch):
    from app.api import home_context

    policy = dict(active_days=180, history_days=730, knowledge_days=0, experience_days=0)
    monkeypatch.setattr(home_context.context_policy, "get_policy", lambda db: policy)
    fid = post(client, "/folders", name="仅剩过期任务")["id"]
    url = BASE + f"/folders/{fid}" + LIB + "&revision=1"
    expired = home_context.now() - timedelta(days=366)
    old, pruned, guard = _add_tasks(
        fid,
        dict(title="过期任务", updated=expired, draft="仍可保留"),
        dict(title="已清理任务", pruned=True),
        dict(title="近期任务"),
    )
    confirmed = url + "&detach_expired=true"
    assert client.delete(confirmed).status_code == 409
    with SessionLocal() as db:
        row = db.get(home_context.HomeTask, int(guard.split(":")[1]))
        row.updated, row.project_ids = expired, [99999999]
        db.commit()
        assert client.delete(confirmed).status_code == 409
        row.project_ids, row.external_key = [], "job:missing-source"
        db.commit()
        assert client.delete(confirmed).status_code == 409
        db.delete(row)
        db.add(
            GenerationJob(
                id="folderBusiness", owner="admin", title="关联任务", status="done", state={"library_id": 1}
            )
        )
        db.commit()
    _add_tasks(fid, dict(external_key="job:folderBusiness", updated=expired))
    items = client.get(BASE + LIB + f"&scope=recent&folder_id={fid}").json()["items"]
    assert [item["key"] for item in items] == ["job:folderBusiness"]
    assert client.delete(confirmed).status_code == 409
    with SessionLocal() as db:
        db.get(GenerationJob, "folderBusiness").updated_at = expired
        db.commit()
    assert client.delete(url).status_code == 409
    assert client.get(BASE + "/" + old + LIB).json()["folder_id"] == fid
    assert client.delete(confirmed).is_success
    detail = client.get(BASE + "/" + old + LIB).json()
    assert detail["folder_id"] == 0 and detail["draft"] == "仍可保留"
    assert client.get(BASE + "/" + pruned + LIB).json()["folder_id"] == 0
    assert client.get(BASE + "/job:folderBusiness" + LIB).json()["folder_id"] == 0
    with SessionLocal() as db:
        assert db.get(GenerationJob, "folderBusiness").state == {"library_id": 1}
