"""AC02–04, AC08–10. Real HTTP routes, local database, no external service."""

import json
from types import SimpleNamespace

import pytest

from app.agent import loop
from app.db import SessionLocal
from app.models import Attachment, GenerationJob
from test_core import client
from test_jobs import story_fixture, story_turn, turn
from test_matrix_recovery import small_card, recover


@pytest.mark.parametrize("count,size", [(2, 16000), (10, 16000), (20, 16000), (40, 16000), (10, 800)])
def test_first_prompt_is_bounded_and_includes_tail(client, count, size):
    with SessionLocal() as db:
        rows = [
            Attachment(
                filename=f"资料{i}.txt",
                uploaded_by="admin",
                stored_path="test",
                extracted_text="甲" * size + f"。末行规则{i}剩余次数不得减少",
            )
            for i in range(count)
        ]
        db.add_all(rows)
        db.flush()
        prompt, _ = loop._build_attachments_prompt(db, [a.id for a in rows])
        assert len(prompt) < 18000
        assert all(f"末行规则{i}剩余次数不得减少" in prompt for i in range(count))
        if size == 800:
            assert prompt.count("甲") == 8000
        else:
            assert "节选" in prompt


def test_changed_material_blocks_confirm_and_follow_up(client, monkeypatch):
    key, cards = story_turn(client, message="允许整卡转赠")
    card = cards[0]
    assert card["materials"]["total"] == 1
    with SessionLocal() as db:
        db.get(Attachment, card["attachment_ids"][0]).extracted_text = "禁止整卡转赠"
        db.commit()
    sent = []
    monkeypatch.setattr(loop, "chat_client", lambda: sent.append(1))
    for action in ("confirm_generation", "question"):
        result = client.post(
            "/api/chat/stream", json=dict(job_id=key, message="能否转赠？", card_action=dict(type=action))
        )
        assert result.status_code == 409, result.text
    assert not sent


def test_own_unrelated_source_and_stale_feedback(client, monkeypatch):
    card = small_card(client, monkeypatch)
    url = "/api/jobs/" + card["job_id"]
    other = story_fixture("甲客户私有正文")
    with SessionLocal() as db:
        foreign = db.get(GenerationJob, other).state["attachment_ids"]
    injected = client.post(
        "/api/chat/stream",
        json=dict(
            job_id=card["job_id"], message="原文？", attachment_ids=foreign, card_action=dict(type="question")
        ),
    )
    assert injected.status_code in (409, 422)
    update = dict(rating=4, expected_revision=card["revision"])
    assert client.put(url + "/rating", json=update).status_code == 200
    checked = recover(client, card, action="ack", basis="已核对原文").json()
    assert checked["revision"] > card["revision"]
    assert client.put(url + "/rating", json=dict(update, rating=1)).status_code == 409
    assert client.put(url + "/rating", json=dict(rating=1)).status_code == 409
    assert client.get(url).json()["rating"] == 4
    assert client.get(url + "/matrix/parts/0?revision=1").status_code == 409
    with SessionLocal() as db:
        db.get(Attachment, card["attachment_ids"][0]).uploaded_by = "removed"
        db.commit()
    assert client.get(url).status_code == 403
    assert client.get(url + f"/matrix/parts/0?revision={checked['revision']}").status_code == 403


def test_no_ambient_memory_or_ocr_address_in_job_prompt(client, monkeypatch):
    from app.services import user_memory

    seen = []
    monkeypatch.setattr(user_memory, "recall_for_prompt", lambda *a, **kw: ([1], "其他任务内部信息"))
    monkeypatch.setattr(loop, "chat_client", lambda: object())
    monkeypatch.setattr(loop, "scene_client", lambda client, key: client)

    def capture(client, key, **options):
        seen.append(json.dumps(options["messages"], ensure_ascii=False))
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="待核对", tool_calls=[]))]
        )

    monkeypatch.setattr(loop.gateway, "complete", capture)
    key = story_fixture("配置字段\n[正文图片1 识别文字]\n请设置 smtp.examp1e.test")
    turn(client, job_id=key)
    assert seen and all("其他任务内部信息" not in item and "smtp.examp1e.test" not in item for item in seen)


def test_private_usage_and_pending_recovery(client, monkeypatch):
    card = small_card(client, monkeypatch)
    url = "/api/jobs/" + card["job_id"]
    usage = client.get(url + "/usage")
    assert usage.status_code == 200
    assert usage.json()["calls"] >= 0 and "stages" in usage.json()
    assert client.get("/api/jobs/not-a-job/usage").status_code == 404
    body = client.get(url).json()["messages"]
    decision = next(c for m in body for c in m["cards"] if c["type"] == "decision_card")
    assert decision["materials"]["items"][0]["status"] == "complete"
    assert "extracted_text" not in str(decision["materials"])


def test_observation_owned_jobs_only_and_no_content(client):
    from app.ai_platform.records import Run

    key = story_fixture("内部需求正文")
    with SessionLocal() as db:
        for owner, trace, amount in [("admin", key, 310), ("else", key, 3900), ("admin", "orphan", 4000)]:
            db.add(
                Run(
                    actor=owner,
                    trace=trace,
                    agent="kasiqa",
                    task="analyze",
                    prompt="qa",
                    model="demo",
                    provider="local",
                    status="ok",
                    elapsed_ms=3,
                    input_tokens=amount,
                    output_tokens=6,
                    cost=None,
                    citations=[],
                )
            )
        db.commit()
    resp = client.get("/api/task-usage/observation")
    assert resp.status_code == 200, resp.text
    (group,) = [g for g in resp.json()["groups"] if g["models"] == ["local:demo"]]
    assert group["tasks"] == group["unpriced_tasks"] == 1
    assert group["tokens_max"] == group["tokens_p50"] == 316
    assert group["cost_p95"] is None and group["error_rate"] == 0
    assert "内部需求正文" not in resp.text and key not in resp.text


@pytest.mark.parametrize("count,size", [(2, 16000), (10, 16000), (20, 16000), (40, 16000), (10, 800)])
def test_replay_local_32k_routes_and_exhausts_all_ranges(client, monkeypatch, count, size):
    """Use the real agent, extractor, router, estimator and local adapter up to the I/O boundary."""
    from app.config import settings
    from app.ai_platform import gateway
    from app.ai_platform.model_mode import use_mode
    from app.services import coverage, jobs, matrix, ollama, task_materials

    monkeypatch.setattr(settings, "LOCAL_CHAT_MODEL", "phase1-replay")
    monkeypatch.setattr(settings, "LOCAL_CHAT_CONTEXT", 32768)
    received, analyses = {}, []

    def send(payload):
        assert payload["options"]["num_ctx"] == 32768
        if payload.get("tools"):
            analyses.append(str(payload["messages"]))
            content = "已分析"
        else:
            sources = json.loads(payload["messages"][-1]["content"])["sources"]
            points = []
            for source in sources:
                body = source["text"]
                sid = source["id"]
                received[sid] = received.get(sid, "") + body
                quote = body[-12:]
                points.append(dict(source_id=sid, quote=quote, point=quote))
            content = json.dumps(dict(points=points))
        return dict(message=dict(content=content), prompt_eval_count=500, eval_count=30)

    monkeypatch.setattr(ollama, "_send", send)
    with use_mode("local"), SessionLocal() as db, gateway.collect("admin") as calls:
        rows = [
            Attachment(
                filename=f"停车场{i}.txt",
                uploaded_by="admin",
                stored_path="test",
                extracted_text="甲" * (size - 18) + f"第{i}场末尾支付回调不得重复放行",
            )
            for i in range(count)
        ]
        db.add_all(rows)
        db.flush()
        ids = [r.id for r in rows]
        job = jobs.create(db, "admin", "多停车场回放", "analysis", ids)
        job.state.update(library_id=1, module_id=None, message="核对支付回调", design_sources=["no_database"])
        db.flush()
        with task_materials.bind(db, job):
            status, _, cards = jobs.decision(db, job, lambda _: None, rows)
            assert status == "decision" and not cards[0]["materials"]["blocked"]
            assert len(analyses) == 1 and analyses[0].count("末尾支付回调不得重复放行") == count
            job.state["confirmed"] = {}
            windows = matrix._windows(job, db)
            cursor = 0
            while cursor < len(windows):
                _, end = matrix._extract(db, job, coverage.build_coverage, windows, cursor, True, False)
                assert end > cursor
                cursor = end
        assert received == {r.id: r.extracted_text for r in rows}
        assert all(c.status == "ok" and c._budget["remaining"] >= 0 and c.provider == "local" for c in calls)
        assert len(calls) > 2 if size > 800 else len(calls) == 2


def test_question_selects_requested_location_even_beyond_directory_page():
    from app.services.task_materials import Document, directory

    head = "## 文档内嵌 UI 图文字识别\nsmtp.examp1e.test\n" + "内容\n" * 1800
    tail = "第八十一页规则\n" + "模糊" * 8000
    doc = head + "--- 第 81 页 ---\n" + tail
    docs = [
        Document(i, f"规则{i}.pdf", doc if i == 42 else "无关内容", {"status": "complete"})
        for i in range(1, 45)
    ]
    for query in ("第 81 页", "第 1804 行", f"第 {doc.index('第八十一页规则') + 1} 字"):
        excerpt = directory(docs, limit=1400, question=f"规则42.pdf 的{query}写了什么？")
        assert "第八十一页规则" in excerpt and len(excerpt) <= 1400
        assert "smtp.examp1e.test" not in excerpt
        start = int(excerpt.split("〔字符 ")[1].split(" ")[0]) - 1
        assert excerpt.split("起〕")[1].startswith(doc[start : start + 20])


def test_incomplete_manifest_is_a_server_gate_and_original_is_not_sent(client, monkeypatch):
    key = story_fixture("只剩标题")
    with SessionLocal() as db:
        job = db.get(GenerationJob, key)
        db.get(Attachment, job.state["attachment_ids"][0]).extracted_text = ""
        db.commit()
    monkeypatch.setattr(loop, "run_chat", lambda *a, **kw: pytest.fail("missing body sent to model"))
    _, (card,) = turn(client, job_id=key)
    assert card["materials"]["blocked"] == 1
    r = client.post("/api/chat/stream", json=dict(job_id=key, card_action=dict(type="confirm_generation")))
    assert r.status_code == 409 and "资料未读全" in r.text
    assert client.get("/api/jobs/" + key).json()["status"] == "decision"
