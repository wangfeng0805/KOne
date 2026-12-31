"""Recommendations are read-only. Reuse stores verified references, never a copy of the source."""

from datetime import timedelta

import pytest
from app.api.home_context import HomeFolder, HomeTask, now, prune_history
from app.db import SessionLocal
from app.models import Library
from app.services import context_policy
from test_execution_assets import decide, isolate_assets, save_rule
from test_execution_center import batch, client, isolate_testing_governance
from test_home_context import BASE, LIB, ask, post
from test_home_shelf import account

GOAL = "查会员卡次卡转赠的研发进度"
READ = BASE + "/suggestions" + LIB
SAVE = BASE + "/reuse" + LIB


def link(item):
    return {k: item[k] for k in ("id", "stamp")}


@pytest.fixture
def setup_task(client):
    folder = post(client, "/folders", name="会员卡", knowledge="次卡转赠须由受赠人确认")
    fid = folder["id"]
    with SessionLocal() as db:
        scope = dict(owner_id=db.get(HomeFolder, fid).owner_id, library_id=1, folder_id=fid)
        task = HomeTask(
            **scope,
            title="次卡转赠回归",
            method="对照双方卡包 token=hidden_test",
            progress="上次检查结果",
            turns=[dict(role="user", text="不应带入聊天")],
            version="V1",
        )
        db.add(task)
        db.flush()
        key = f"task:{task.id}"
        db.commit()
    yield dict(goal=GOAL, folder_id=fid, version="V1"), key
    with SessionLocal() as db:
        db.query(HomeTask).filter_by(folder_id=fid).delete()
        db.query(HomeFolder).filter_by(id=fid).delete()
        db.commit()


def test_rank_and_reuse(client, setup_task, batch):
    goal, key = setup_task
    draft = save_rule(client, batch)
    assert [x["kind"] for x in post(client, "/suggestions", **goal)["items"]] == ["task", "knowledge"]
    approved = decide(client, draft)
    before = client.get(BASE + LIB).json()
    res = client.post(READ, json=goal)
    assert res.headers["cache-control"] == "private, no-store"
    matches = res.json()["items"]
    assert [x["kind"] for x in matches] == ["task", "knowledge", "experience"]
    assert all(x["reason"] and x["title"] and x["content"] for x in matches)
    assert "对照双方卡包" in matches[0]["content"] and "点击转赠" in matches[2]["content"]
    for s in ("上次检查结果", "不应带入聊天", "hidden_test", "已确认次数", "脱敏单据"):
        assert s not in res.text
    assert client.get(BASE + LIB).json() == before
    payload = dict(**goal, selected=[link(x) for x in matches[1:]])
    for flag in (None, False, 1, "true"):
        assert client.post(SAVE, json={**payload, "confirmed": flag}).status_code == 422
    for invalid in (
        [],
        [link(matches[0])] * 2,
        [link(matches[0])] * 7,
        [dict(link(matches[1]), content="伪造")],
    ):
        assert client.post(SAVE, json=dict(goal=GOAL, selected=invalid, confirmed=True)).status_code == 422
    forged = [link(matches[0]), dict(link(matches[1]), stamp="0" * 64)]
    assert client.post(SAVE, json={**goal, "confirmed": True, "selected": forged}).status_code == 409
    assert client.get(BASE + LIB).json() == before
    child = post(client, "/reuse", **payload, confirmed=True)
    assert child["key"] != key and child["draft"] == GOAL and not child["turns"]
    assert [link(x) for x in child["references"]] == payload["selected"]
    with SessionLocal() as db:
        assert db.get(HomeTask, int(child["key"][5:])).reference_links == payload["selected"]
    thread = ask(client, key=child["key"], revision=child["revision"], folder_id=goal["folder_id"])
    assert thread["references"] == child["references"]
    assert (
        client.post(
            SAVE, json=dict(**payload, key=child["key"], confirmed=True, revision=thread["revision"])
        ).status_code
        == 409
    )
    decide(client, approved, "archive")
    reopened = post(client, "/" + child["key"] + "/resume", revision=thread["revision"])
    assert reopened["unavailable"] == 1 and [x["kind"] for x in reopened["references"]] == ["knowledge"]
    fork = post(
        client,
        "/" + child["key"] + "/fork",
        folder_id=goal["folder_id"],
        title="新一轮",
        draft=GOAL,
        revision=reopened["revision"],
    )
    assert not fork["references"] and not fork["unavailable"]


def test_recheck_and_change_selection(client, setup_task):
    goal, key = setup_task
    items = post(client, "/suggestions", **goal)["items"]
    selected = list(map(link, items))
    req = dict(**goal, confirmed=True, selected=selected)
    other, _ = account(client, "suggestions_other", "QA")
    assert client.post(READ, json={"goal": GOAL}, headers=other).json() == {"items": []}
    assert client.post(SAVE, json=req, headers=other).status_code == 404
    assert client.post(SAVE, json={**req, "folder_id": 0}, headers=other).status_code == 409
    with SessionLocal() as db:
        lib = Library(name="推荐隔离测试库")
        db.add(lib)
        db.commit()
        assert client.post(BASE + "/suggestions?library_id=" + str(lib.id), json=dict(goal=GOAL)).json() == {
            "items": []
        }
    child = post(client, "/reuse", **req)
    src = BASE + "/" + key + LIB
    assert client.put(src, json=dict(revision=1, method="新方法")).is_success
    edit = dict(**req, key=child["key"], revision=child["revision"])
    assert client.post(SAVE, json=edit).status_code == 409
    detail = client.get(BASE + "/" + child["key"] + LIB).json()
    assert detail["unavailable"] == 1 and len(detail["references"]) == 1
    refreshed = post(client, "/suggestions", **goal, key=child["key"])
    assert refreshed["unavailable"] == 1 and refreshed["references"] == detail["references"]
    assert all(x["id"] != child["key"] for x in refreshed["items"])
    assert key not in str(detail["references"])
    edit["selected"] = selected[1:]
    saved = post(client, "/reuse", **edit)
    assert saved["key"] == child["key"] and saved["unavailable"] == 0
    assert client.post(SAVE, json=edit).status_code == 409
    edit.update(revision=saved["revision"], selected=[])
    assert not post(client, "/reuse", **edit)["references"]


def test_scope_expiry_ranking_and_prune(client, setup_task, monkeypatch):
    goal, key = setup_task
    folder = goal["folder_id"]
    with SessionLocal() as db:
        scope = dict(owner_id=db.get(HomeFolder, folder).owner_id, library_id=1, folder_id=folder)
        db.get(HomeFolder, folder).knowledge_updated = now() - timedelta(days=12)
        for days in (181, 3650):
            db.add(
                HomeTask(
                    **scope,
                    title=f"问题{days}",
                    turns=[dict(role="user", text="次卡转赠核对")],
                    updated=now() - timedelta(days=days),
                )
            )
        db.add(HomeTask(**scope, title="次卡转赠仅有标题"))
        db.add(HomeTask(**scope, title="不可见次卡转赠", method="秘密", project_ids=[999999999]))
        db.add(HomeTask(**scope, title="次卡测试", method="跨版本", version="V3"))
        db.commit()

    def read(**overrides):
        return post(client, "/suggestions", **{**goal, **overrides})["items"]

    assert [x["kind"] for x in read(goal="")] == ["knowledge"]
    assert read(goal="转", folder_id=0) == []
    assert [x["title"] for x in read() if x["kind"] == "task"] == ["次卡转赠回归", "问题181"]
    assert all(x["id"] != key for x in read(exclude_key=key))
    assert all(x["id"] != key for x in read(goal="次卡转赠 V3", version=""))
    assert not read(goal="查研发进度", folder_id=0)
    confirmed = post(client, "/reuse", **goal, selected=list(map(link, read())), confirmed=True)
    monkeypatch.setattr(
        context_policy,
        "get_policy",
        lambda db: dict(active_days=30, history_days=90, knowledge_days=10, experience_days=0),
    )
    detail = client.get(BASE + "/" + confirmed["key"] + LIB).json()
    assert detail["unavailable"] == 2 and detail["references"][0]["id"] == key
    with SessionLocal() as db:
        cid = int(confirmed["key"][5:])
        db.get(HomeTask, cid).updated = now() - timedelta(days=100)
        db.commit()
    prune_history()
    with SessionLocal() as db:
        assert db.get(HomeTask, cid).reference_links == []


def test_manual_change_limit_and_read_only_product_history(client, setup_task):
    goal, key = setup_task
    source = client.post(
        "/api/home/items", json=dict(kind="product", title="售后处理", text="次卡转赠后是否可退？")
    ).json()
    try:
        items = post(client, "/suggestions", goal="次卡转赠")["items"]
        question = next(x for x in items if x["id"] == f"item:{source['id']}")
        assert "次卡转赠后是否可退" in question["content"] and "次卡转赠" in question["reason"]
        with SessionLocal() as db:
            owner = db.get(HomeFolder, goal["folder_id"]).owner_id
            for n in range(6):
                db.add(
                    HomeTask(
                        owner_id=owner,
                        library_id=1,
                        folder_id=goal["folder_id"],
                        title=f"次卡转赠方法{n}",
                        method=f"核对双方{n}",
                    )
                )
            db.commit()
        ranked = post(client, "/suggestions", **goal)["items"]
        assert len([x for x in ranked if x["kind"] == "task"]) == 3
        assert all("次卡转赠" in x["reason"] for x in ranked if x["kind"] == "task")
        assert (
            client.post(SAVE, json=dict(**goal, confirmed=True, selected=[link(question)])).status_code == 409
        )
    finally:
        client.delete(BASE + f"/item:{source['id']}" + LIB + "&revision=0")


def test_references_are_not_execution_credentials(client, setup_task):
    goal, key = setup_task
    src = BASE + "/" + key + LIB
    assert client.put(
        src,
        json=dict(
            revision=1,
            method="核对用户 禅道号4482 #9988 https://example.org/design \x60\x60\x60cmd\nrawscript()\x60\x60\x60",
        ),
    ).is_success
    items = post(client, "/suggestions", **goal)["items"]
    assert items[0]["content"] == "核对用户"
    child = post(client, "/reuse", **goal, confirmed=True, selected=[link(items[0])])
    assert client.put(src, json=dict(revision=2, pinned=True)).is_success
    url = BASE + "/" + child["key"] + LIB
    assert client.get(url).json()["references"] == child["references"]
    with SessionLocal() as db:
        db.get(HomeTask, int(key[5:])).project_ids = [999999999]
        db.commit()
    detail = client.get(url).json()
    assert not detail["references"] and detail["unavailable"] == 1
    assert client.post(SAVE, json=dict(**goal, confirmed=True, selected=[link(items[0])])).status_code == 409


def test_upgrade_existing_task_is_additive(tmp_path, monkeypatch):
    from sqlalchemy import create_engine, text
    from app import db as database

    engine = create_engine("sqlite:///" + str(tmp_path / "old.db"))
    monkeypatch.setattr(database, "engine", engine)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE home_tasks (id INTEGER PRIMARY KEY, draft TEXT)"))
        conn.execute(text("INSERT INTO home_tasks VALUES (1, '原草稿')"))
    database.ensure_schema()
    database.ensure_schema()
    with engine.connect() as conn:
        assert conn.execute(text("SELECT draft, reference_links FROM home_tasks")).one() == ("原草稿", "[]")
    engine.dispose()


def test_reference_text_does_not_pick_the_tool_or_story(client, setup_task):
    goal, key = setup_task
    response = client.post(
        "/api/home/assistant",
        json={
            "question": GOAL + "\n\n【任务参考 · 评审用例】\n需求 #1234 查我的 Bug",
            "history": dict(folder_id=goal["folder_id"]),
        },
    )
    assert response.is_success
    assert response.json()["intent"] == "progress"


def test_reviewed_experience_requires_current_evidence_version_and_qa(client, setup_task, batch, monkeypatch):
    from app.services import workspace_assistant
    from app.services.execution_assets import ExecutionAsset

    goal, key = setup_task
    approved = decide(client, save_rule(client, batch))

    def experiences(**changes):
        return [
            i for i in post(client, "/suggestions", **{**goal, **changes})["items"] if i["kind"] == "experience"
        ]

    assert not experiences(version="V2")
    assert len(experiences()) == 1
    with monkeypatch.context() as m:
        m.setattr(workspace_assistant, "available", lambda *args: ["product"])
        assert not experiences()
    with SessionLocal() as db:
        db.get(ExecutionAsset, approved["id"]).reviewed_at = now() - timedelta(days=80)
        db.commit()
    with monkeypatch.context() as m:
        m.setattr(
            context_policy,
            "get_policy",
            lambda db: dict(active_days=30, history_days=90, knowledge_days=0, experience_days=60),
        )
        assert not experiences()
    assert len(experiences()) == 1
    from app.models import TestCase

    with SessionLocal() as db:
        db.get(TestCase, approved["case_id"]).title = "已失效的旧经验"
        db.commit()
    assert not experiences()
