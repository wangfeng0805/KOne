"""Read-only impact answers on an isolated test database."""
from datetime import datetime

import pytest
from sqlalchemy.orm.attributes import flag_modified

from app.ai_platform import gateway
from app.db import SessionLocal
from app.models import GenerationJob, Run
from app.services import jobs
from test_core import client


def _sample(number, owner="admin", *, assessed=True, title="预约取消", revision=3):
    with SessionLocal() as db:
        job = jobs.story_job(db, owner, {"story": {"id": number, "title": "停车"},
                                       "tasks": [], "attachment_ids": []})
        job.status = "coverage"
        groups = [{"id": f"F{i}", "title": title, "system": "乙", "priority": "P1"} for i in range(3)]
        risk = {"strategies": {"standard": {"total": 2}},
                "ratings": {"F0": {"minimum":"smoke"}, "F1":{"minimum":"standard"}, "F2":{"minimum":"full"}}}
        if assessed:
            risk["impact"] = {"baseline": 2, "total": 1, "deferred": 1, "ratings": {
                "F0": {"included":True, "category":"核心保障", "reason":"保留冒烟范围"},
                "F1": {"included":False, "category":"暂缓", "reason":"本期未涉及预约"},
                "F2": {"included":False, "category":"完整测试", "reason":"不属于标准范围"}}}
        jobs.append(job, "test", [{"type":"coverage","revision":revision,"refinement":{"retained":3},
                                    "items":[{"id":"T1","point":title,"refinement":{"stale":False}}],
                                    "scenarios":{"flows":{"groups":groups, "risk":risk}}}])
        db.commit()
        return job.id


@pytest.fixture
def sample(client):
    created = []
    def make(*args, **kwargs):
        jid = _sample(*args, **kwargs)
        created.append(jid)
        return jid
    yield make
    if created:
        with SessionLocal() as db:
            db.query(GenerationJob).filter(GenerationJob.id.in_(created)).delete(synchronize_session=False)
            db.commit()


@pytest.fixture
def ask(client, monkeypatch):
    calls = []
    def forbidden(*a, **kw):
        calls.append(True)
        raise AssertionError("guide lookup must not start inference")
    monkeypatch.setattr(gateway,"complete",forbidden)
    def send(question, mode="hybrid", **extra):
        reply=client.post("/api/guide/ask",headers={"X-AI-Mode":mode},data={"question":question,**extra})
        assert not calls
        return reply
    yield send
    assert not calls


def test_impact_question_reads_only_the_right_snapshot(ask, sample):
    jid=sample(81225)
    sample(812250, title="其他需求")
    sample(81225, "someone_else", title="不应显示")
    with SessionLocal() as db:
        before=db.get(GenerationJob,jid).state
        calls=db.query(Run).filter_by(agent="guide").count()
    for mode in ("local","hybrid","cloud"):
        res=ask("#81225 为什么标准测试从355项裁剪到334项，暂缓的21项在哪里看？",mode).json()
        assert res["route"]=="data" and not res["model"] and not res["fallback"]
        assert "2 项" in res["answer"] and "355" not in res["answer"]
        assert res["impact"]["job_id"]==jid and res["impact"]["revision"]==3
        assert res["impact"]["items"]==[dict(id="F1",system="乙",title="预约取消",priority="P1",reason="本期未涉及预约")]
        assert res["sources"][0]["id"]=="impact"
    with SessionLocal() as db:
        assert before==db.get(GenerationJob,jid).state
        assert calls==db.query(Run).filter_by(agent="guide").count()


def test_lookup_context_and_unavailable_data(ask, sample):
    earlier=sample(801)
    newer=sample(801, assessed=False,revision=4)
    private=sample(802,"someone_else")
    with SessionLocal() as db:
        db.get(GenerationJob, earlier).updated_at = datetime(2020, 1, 1)
        db.commit()
    assert "没有有效" in ask("需求801的变更影响怎么看？").json()["answer"]
    with SessionLocal() as db:
        db.get(GenerationJob, newer).updated_at = datetime(2020, 1, 1)
        db.commit()
    assert "同时更新" in ask("#801 暂缓明细").json()["answer"]
    res=ask("当前需求暂缓了哪些？",job_id=earlier).json()
    assert res["impact"]["job_id"]==earlier
    assert ask("＃８０１ 暂缓了哪些？",job_id=earlier).json()["impact"]["job_id"]==earlier
    for q,jid in [("#802 本次暂缓",earlier),("当前需求暂缓了哪些？",private),
                  ("#801 和 #802 暂缓的内容有哪些？",newer),("#803 标准测试裁剪原因","")]:
        result=ask(q,job_id=jid).json()
        assert result["route"]=="data" and "impact" not in result and "预约取消" not in str(result)
    assert ask("如何查看本次暂缓？",job_id=earlier).json()["route"]=="manual"


def test_stale_or_inconsistent_review_is_not_linked(ask, sample):
    jid = sample(806)
    with SessionLocal() as db:
        job = db.get(GenerationJob, jid)
        card = jobs.card_of(job, "coverage")
        card["scenarios"]["flows"]["risk"]["impact"]["total"] = 3
        flag_modified(job, "state")
        db.commit()
    result = ask("#806 暂缓明细").json()
    assert "impact" not in result and "不符" in result["answer"]
    with SessionLocal() as db:
        job = db.get(GenerationJob, jid)
        jobs.card_of(job, "coverage")["items"][0]["refinement"]["stale"] = True
        flag_modified(job, "state")
        db.commit()
    result = ask("#806 暂缓明细").json()
    assert "impact" not in result and "没有有效" in result["answer"]


def test_lookup_requires_qa(ask, monkeypatch):
    from app.ai_platform import registry
    monkeypatch.setattr(registry, "visible", lambda db,user: {})
    assert ask("#801 暂缓哪些？").status_code==403
    assert ask("如何查看本次暂缓？").json()["route"]=="manual"
