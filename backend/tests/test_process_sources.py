"""Real, server-observed evidence only. All data is local to the disposable test database."""
from types import SimpleNamespace as NS
from uuid import uuid4

import pytest

from app.agent import loop
from app.db import SessionLocal
from app.models import GenerationJob, TestCase
from app.services import enterprise, jobs
from test_core import client, _call
from test_delegate import detail, queue
from test_design_assist import publish
from test_enterprise import offline
from test_home_prd_job import submit
from test_job_process import events, timeline
from test_jobs import checked_coverage, story_fixture, turn
from test_object_images import bucket


def sources(rows):
    return [s for r in rows for s in r.get("sources", [])]


@pytest.fixture
def history(client):
    with SessionLocal() as db:
        case = TestCase(library_id=1, title="允许离线核销时撤销入场",
                        steps=[{"step": "撤销", "expected": "已撤销"}], revision=3)
        db.add(case)
        db.commit()
        key = case.id
    yield key
    with SessionLocal() as db:
        db.query(TestCase).filter_by(id=key).delete()
        db.commit()


def test_read_prd_match_knowledge_and_hide_revoked_revision(client, bucket):
    key = publish("次卡转赠成功后检查持有人身份，不要复制全文", knowledge_type="业务说明")
    jid = submit(client).json()["job_id"]
    aid = detail(client, jid)["messages"][0]["cards"][0]["attachment_ids"][0]
    stream = events(client, job_id=jid, attachment_ids=[aid], design_sources=["knowledge"])
    rows = timeline(stream)
    refs = sources(rows)
    assert any(r["kind"] == "prd" and r["usage"] == "read" and r["title"] == "转赠规则.md" for r in refs)
    assert any(r["kind"] == "knowledge" and r["usage"] == "match" and r["title"] == "产品业务说明" for r in refs)
    assert "不要复制全文" not in str(rows) and "example.invalid" not in str(rows)
    assert rows == detail(client, jid)["messages"][-1]["process"]
    with SessionLocal() as db:
        assert "产品业务说明" not in str(db.get(GenerationJob, jid).state)
        db.get(enterprise.Source, key).allow_ai = False
        db.commit()
    replay = detail(client, jid)["messages"][-1]["process"]
    assert "产品业务说明" not in str(replay) and "ek:" not in str(replay)
    assert "不可见" in str(replay) and "转赠规则.md" in str(replay)


def test_coverage_matches_are_distinct_from_confirmed_reuse(client, history):
    jid = story_fixture("允许离线核销时撤销入场")
    first = timeline(events(client, job_id=jid))
    assert any(r["kind"] == "story" and "#4482" in r["title"] for r in sources(first))
    stream = events(client, job_id=jid, card_action=dict(type="confirm_generation"))
    rows = timeline(stream)
    assert any(r["kind"] == "case" and r["usage"] == "match" and r["id"] == history
               and r["revision"] == 3 for r in sources(rows))
    assert not any(r["usage"] == "reuse" for r in sources(rows))
    card = next(e["card"] for e in stream if e["type"] == "card")
    for p in card["items"]:
        p["selected"] = any(c["id"] == history for c in p.get("candidates", []))
        if p["selected"]:
            p.update(action="复用", case_ids=[history])
    action = checked_coverage(client, card, save=True)
    completed = timeline(events(client, job_id=jid, card_action=action))
    assert any(r["usage"] == "reuse" and r["id"] == history for r in sources(completed))
    def visible_cases(messages):
        return [s for m in messages for s in sources(m.get("process", [])) if s["kind"] == "case"]

    before = detail(client, jid)["messages"]
    assert completed == before[-1]["process"]
    with SessionLocal() as db:
        case = db.get(TestCase, history)
        case.revision += 1
        case.title = "其他修订"
        db.commit()
    # Other matching cases in the shared disposable library retain their own revisions.
    after = detail(client, jid)["messages"]
    assert visible_cases(after) == [s for s in visible_cases(before) if s["id"] != history]


def test_new_batch_records_only_selected_evidence(client, bucket, monkeypatch):
    jid = submit(client, content="次卡转赠成功后原持有人不得核销。").json()["job_id"]
    aid = detail(client, jid)["messages"][0]["cards"][0]["attachment_ids"][0]
    turn(client, job_id=jid, attachment_ids=[aid])
    _, cards = turn(client, job_id=jid, card_action={"type": "confirm_generation"})

    def draft(*args, **kwargs):
        yield {"type": "card", "card": {"type": "case_drafts", "items": [
            {"title": "转赠后核销", "steps": [{"step": "扫码", "expected": "拒绝核销"}],
             "point_ids": [p["id"] for p in cards[0]["items"]]}]}}

    monkeypatch.setattr(loop, "run_chat", draft)
    rows = timeline(events(client, job_id=jid, card_action=checked_coverage(client, cards[0])))
    assert any(s["usage"] == "context" and s["kind"] == "prd" and "第 1 行" in s["location"]
               for s in sources(rows))
    assert "原持有人不得核销" not in str(rows)
    assert rows == detail(client, jid)["messages"][-1]["process"]


def test_chat_tool_sources_are_scoped_to_actual_calls(client, history, monkeypatch):
    turns = iter([[_call("one", "get_case", {"case_id": history})],
                  [_call("two", "final_answer", {"answer": "SECRET"})]])
    def create(**kwargs):
        msg = NS(content="SECRET", tool_calls=next(turns), reasoning_content="SECRET")
        return NS(choices=[NS(message=msg)], usage=NS(prompt_tokens=7, completion_tokens=4))
    monkeypatch.setattr(loop, "chat_client", lambda: NS(chat=NS(completions=NS(create=create))))
    rows = timeline(events(client, message="查询历史用例", session_id=uuid4().hex))
    assert any(s["usage"] == "read" and s["kind"] == "case" and s["id"] == history
               and s["revision"] == 3 for s in sources(rows))
    assert "已撤销" not in str(rows)


def test_live_before_confirmation_pins_story_scope_and_rechecks_access(client, monkeypatch):
    source = publish("转赠成功后禁止原持有人核销", product="会员卡", version="v2")
    jid = story_fixture("转赠成功后禁止原持有人核销")
    with SessionLocal() as db:
        job = db.get(GenerationJob, jid)
        story = jobs.card_of(job, "zentao_story")
        story["story"]["product"] = "会员卡"
        story["meta"]["version"] = "v2"
        jobs.save(job)
        db.commit()
    live = []
    def during_chat(*args, **kwargs):
        url = "/api/jobs/" + jid + "/process"
        live.append(client.get(url).json()["running_process"])
        with SessionLocal() as db:
            db.get(enterprise.Source, source).allow_ai = False
            db.commit()
        live.append(client.get(url).json()["running_process"])
        return iter([])

    monkeypatch.setattr(loop, "run_chat", during_chat)
    rows = timeline(events(client, job_id=jid, design_sources=["knowledge"]))
    assert "产品业务说明" in str(rows) and "产品业务说明" in str(live[0])
    assert "产品业务说明" not in str(live[1])
    assert "产品业务说明" not in str(detail(client, jid)["messages"][-1]["process"])
    assert "_pins" not in str(live)


def test_attachment_same_id_does_not_retarget_history(client, bucket):
    from app.models import Attachment
    jid = submit(client).json()["job_id"]
    aid = detail(client, jid)["messages"][0]["cards"][0]["attachment_ids"][0]
    turn(client, job_id=jid, attachment_ids=[aid])
    with SessionLocal() as db:
        db.get(Attachment, aid).filename = "另一文档.md"
        db.commit()
    rows = detail(client, jid)["messages"][-1]["process"]
    assert "另一文档" not in str(rows) and "不可见" in str(rows)


def test_actual_personal_story_intake_lists_sources_without_arguments(client, queue):
    from test_personal_story import submit as read_story
    jid = read_story(client, note="SECRET")
    queue.pop()()
    rows = detail(client, jid)["messages"][-1]["process"]
    assert any(s["kind"] == "story" and "#4482" in s["title"] for s in sources(rows))
    assert "_pins" not in str(rows) and "SECRET" not in str(rows) and "chandao.net" not in str(rows)


def test_extraction_reports_actual_read_before_worker_returns(client, monkeypatch):
    jid = story_fixture("按员工权限控制核销按钮")
    turn(client, job_id=jid)
    observed = []
    real = jobs.build_coverage

    def build(*args, **kwargs):
        observed.extend(client.get(f"/api/jobs/{jid}/process").json()["running_process"])
        return real(*args, **kwargs)

    monkeypatch.setattr(jobs, "build_coverage", build)
    rows = timeline(events(client, job_id=jid, card_action={"type": "confirm_generation"}))
    read = [r for r in sources(observed) if r["usage"] == "read"]
    assert read and read[0]["kind"] == "story" and "字符 1" in read[0]["location"]
    assert any(s["usage"] == "cite" and "T01" in s["location"] for s in sources(rows))
    assert "按员工权限控制" not in str(observed)


def test_automatic_answers_distinguish_authorized_matches_and_verified_citations(client, monkeypatch):
    from app.services import job_process, resolution
    from test_resolution import model, question

    publish("邮件配置按环境自动选择", product="图库")
    jid = story_fixture("查看邮件配置")
    with SessionLocal() as db:
        job = db.get(GenerationJob, jid)
        job.state.update(library_id=1, delegation={"employee": "kasiqa", "sources": ["knowledge"]})
        card = question()
        card["questions"][0].update(question="邮件配置如何选择环境？", options=["自动选择", "手动选择"])
        hit = enterprise.retrieve(db, job.owner, 1, "邮件配置", product="图库")[0]
        model(monkeypatch, dict(id="q1", answer="自动选择", source="rule:" + hit["id"], quote=hit["text"]))
        stream = []
        with job_process.capture(stream.append, job.owner, job.id):
            answers = resolution.questions(db, job, card)
            job_process.finish("结束")
        assert answers
        rows = timeline(stream)
        assert [s["usage"] for s in sources(rows) if s.get("id") == hit["id"]] == ["match", "cite"]
        assert hit["text"] not in str(rows)


def test_live_case_tool_honors_non_task_project(client, history, monkeypatch):
    with SessionLocal() as db:
        db.get(TestCase, history).projects = ["项目甲"]
        db.commit()

    def read(project):
        turns = iter([[_call("one", "get_case", {"case_id": history})],
                      [_call("two", "final_answer", {"answer": "完成"})]])
        def create(**kwargs):
            msg = NS(content="", tool_calls=next(turns))
            return NS(choices=[NS(message=msg)], usage=NS(prompt_tokens=7, completion_tokens=4))
        monkeypatch.setattr(loop, "chat_client", lambda: NS(chat=NS(completions=NS(create=create))))
        return sources(timeline(events(client, message="查一下历史用例", project=project, session_id=uuid4().hex)))

    assert not read("项目乙")
    assert any(s["id"] == history for s in read("项目甲"))


def test_legacy_process_without_pins_is_unchanged(client):
    jid = story_fixture("旧记录")
    row = {"label": "原始步骤", "status": "ok", "kind": "step"}
    with SessionLocal() as db:
        job = db.get(GenerationJob, jid)
        jobs.append(job, "历史记录", process=[row])
        db.commit()
    assert detail(client, jid)["messages"][-1]["process"] == [row]


def test_private_history_and_batch_progress_never_cached(client):
    jid = story_fixture("查询会员")
    turn(client, job_id=jid)
    turn(client, job_id=jid, card_action={"type": "confirm_generation"})
    for suffix in ("", "/matrix/analysis"):
        response = client.get(f"/api/jobs/{jid}{suffix}")
        assert response.is_success
        assert response.headers.get("cache-control") == "private, no-store"
        assert "_pins" not in response.text and "process_sources" not in response.text


def test_duplicate_sources_are_bounded_and_cleaned_up_at_checkpoint(client):
    from app.services import job_process, process_sources
    jid = story_fixture("查询会员")
    with SessionLocal() as db, job_process.capture(lambda _: None):
        job = db.get(GenerationJob, jid)
        card = {}
        pins = [process_sources.document(job, i, "确认卡") for i in range(-1, -60, -1)]
        job_process.mark("选取依据", sources=process_sources.collect(db, job, "cite", pins + pins))
        job_process.checkpoint(job, card, "本批完成")
        rows = process_sources.replay(db, job, card["batch_process"])
        assert len(sources(rows)) == 48 and rows[0]["source_count"] == 59
        assert "_pins" not in str(card)
        for _ in range(100):
            job_process.mark("后续步骤")
        job_process.checkpoint(job, card, "下批完成")
        assert not job.state.get("process_sources")


def test_manual_extension_and_unverified_retry_have_distinct_steps(client, monkeypatch):
    from test_matrix_batches import payload, seed, wait_for
    from test_matrix_recovery import recover
    from app.services import coverage

    monkeypatch.setattr(coverage.llm, "chat_client", lambda: None)
    url, first = seed(client, monkeypatch)
    saved = client.post(url.removesuffix("/analysis"), json=dict(**payload(first), more=True)).json()
    assert saved["cursor"] == 2
    assert any(s.get("kind") == "story" for s in sources(saved.get("batch_process", [])))
    assert recover(client, saved, action="retry", part_index=0).status_code == 202
    retried = wait_for(client, url, "paused")
    result = retried["batch_process"][-1]
    assert result["status"] == "warning" and "第 1 段" in result["detail"]
    assert "_pins" not in str(retried["batch_process"])
