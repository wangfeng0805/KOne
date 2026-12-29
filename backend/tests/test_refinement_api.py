"""Coverage refinement must be reversible, owner-scoped and generation-free."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app import services
from app.ai_platform.records import Profile, Run
from app.db import SessionLocal
from app.models import GenerationJob, Operation, User
from app.services import jobs, llm
from app.services.auth import create_token
from test_core import add_tester, client


def seed(**overrides):
    rows = [
        dict(id=f"T{i:02}", point=f"测试点 {i}", rule_id=f"R{i:02}", source=f"来源 {i}",
             dimension="业务", action="新增", selected=i not in (6, 7), case_ids=[], evidence_ids=[])
        for i in range(1, 8)
    ]
    rows[5]["exclusion"] = "已人工排除"
    with SessionLocal() as db:
        job = jobs.create(db, "admin", "测试需求", "coverage", [])
        job.state.update(library_id=1, confirmed={"selected_scopes": ["验收"]},
                         delegation={"employee": "kasiqa", "sources": []})
        card = dict(type="coverage", items=rows, cursor=2, total_parts=2, revision=3,
                    analysis={"status": "completed", "calls": 2})
        card.update(overrides)
        jobs.append(job, "请核对", [card])
        db.commit()
        return f"/api/jobs/{job.id}/matrix/refine", card


def test_qa_owner_and_required_revision(client):
    url, _ = seed()
    assert client.post(url, json={}).status_code == 422
    assert client.post(url, json={"revision": 2}).status_code == 409
    with SessionLocal() as db:
        other = User(username="refinement-tester", password_hash="unused")
        add_tester(db, other)
        db.flush()
        auth = {"Authorization": f"Bearer {create_token(other)}"}
        db.commit()
        assert client.post(url, headers=auth, json={"revision": 3}).status_code == 404
        db.merge(Profile(user_id=other.id, jobs=["PM"]))
        db.commit()
        assert client.post(url, headers=auth, json={"revision": 3}).status_code == 403


@pytest.mark.parametrize("changes", [
    {"cursor": 1}, {"_submitted": True}, {"analysis": {"status": "running"}}, {"items": []},
])
def test_only_complete_editable_coverage(client, changes):
    url, _ = seed(**changes)
    assert client.post(url, json={"revision": 3}).status_code == 409


def test_non_coverage_job_is_never_advanced(client):
    url, card = seed()
    with SessionLocal() as db:
        job = db.get(GenerationJob, card["job_id"])
        job.status = "generating"
        db.commit()
    assert client.post(url, json={"revision": 3}).status_code == 409


def counts(annotations):
    decisions = [a["decision"] for a in annotations]
    ready, pending = decisions.count("保留"), decisions.count("待确认")
    return dict(original=len(decisions), ready=ready, pending=pending, retained=ready + pending,
                merged=decisions.count("合并"), technical=decisions.count("仅参考"),
                out_of_scope=decisions.count("范围外"), excluded=decisions.count("已排除"))


@pytest.fixture
def evaluator(monkeypatch):
    def forbid(*args, **kwargs):
        pytest.fail("精简不应调用模型")

    def evaluate(items, title, confirmed):
        assert title == "测试需求" and confirmed == {"selected_scopes": ["验收"], "_task_dates": {}, "_sections": {}}
        choices = ["保留", "合并", "仅参考", "范围外", "待确认", "保留", "保留"]
        notes = [
            dict(decision="已排除" if row.get("exclusion") else decision, reason="判断依据",
                 system="系统", kind="业务", priority="P1", necessity="必要")
            for row, decision in zip(items, choices, strict=True)
        ]
        notes[0]["merged_ids"] = ["T02"]
        notes[1]["duplicate_of"] = "T01"
        return notes, dict(counts(notes), method="规则")

    monkeypatch.setattr(llm, "chat_client", forbid)
    monkeypatch.setattr(llm, "embed", forbid)
    engine = SimpleNamespace(evaluate=evaluate, summarize=counts, task_dates=lambda db, job: {},
                             document_sections=lambda db, job: {})
    monkeypatch.setattr(services, "point_evaluation", engine, raising=False)
    return engine


def apply(client, url, revision, **kwargs):
    result = client.post(url, json=dict(revision=revision, **kwargs))
    assert result.is_success, result.text
    return result.json()


def test_refine_and_undo_server_stock_preserve_originals(client, evaluator):
    url, card = seed()
    result = apply(client, url, 3)
    rows = result["items"]
    assert result["revision"] == 4 and result["analysis"] == card["analysis"]
    assert [x["id"] for x in rows] == [x["id"] for x in card["items"]]
    assert [x["selected"] for x in rows] == [True, False, False, False, False, False, False]
    assert rows[0]["refinement"]["merged_ids"] == ["T02"]
    assert "T01" in rows[1]["exclusion"] and "仅参考" in rows[2]["exclusion"]
    assert "范围外" in rows[3]["exclusion"] and not rows[4].get("exclusion")
    assert rows[5]["exclusion"] == "已人工排除" and rows[5]["refinement"]["decision"] == "已排除"
    assert result["refinement"] == dict(counts([x["refinement"] for x in rows]), method="规则")
    assert all("stale_case" in x and "sources" in x and "_before_refine" not in x for x in rows)
    reopened = client.get(url.removesuffix("/matrix/refine")).json()
    assert reopened["status"] == "coverage" and reopened["messages"][-1]["cards"][0] == result
    again = apply(client, url, 4)
    assert again == result == apply(client, url, 4, items=rows)
    reverted = apply(client, url, again["revision"], undo=True)
    assert reverted["refinement"] is None
    twice = apply(client, url, reverted["revision"], undo=True)
    assert twice == reverted
    with SessionLocal() as db:
        job = db.get(GenerationJob, card["job_id"])
        assert jobs.card_of(job, "coverage")["items"] == card["items"]
        assert job.state["confirmed"] == {"selected_scopes": ["验收"]}
        assert not jobs.card_of(job, "case_drafts") and job.status == "coverage"
        assert db.query(Run).filter_by(trace=job.id).count() == 0
        assert db.query(Operation).filter_by(target=job.id).count() >= 2


def test_manual_review_and_corrections_survive_reassessment(client, evaluator):
    url, card = seed()
    rows = card["items"]
    rows[0].update(selected=False, source="伪造", refinement={"decision": "合并"})
    result = apply(client, url, 3, items=rows)
    rows = result["items"]
    assert rows[0]["source"] == "来源 1" and not rows[0]["selected"]
    rows[1].update(selected=True, exclusion="")
    rows[2].update(exclusion="人工排除，不在本版")
    rows[4].update(selected=True)
    saved = apply(client, url.removesuffix("/refine"), result["revision"], items=rows)
    assert saved["refinement"]["stale"] and saved["items"][1]["refinement"]["stale"]
    assert saved["items"][0]["refinement"]["stale"]  # The merge target also lists T02.
    assert not saved["items"][3]["refinement"].get("stale")
    updated = apply(client, url, saved["revision"], items=saved["items"])
    rows = updated["items"]
    assert rows[1]["selected"] and rows[1]["refinement"]["decision"] == "保留"
    assert not rows[1]["refinement"].get("duplicate_of") and not rows[0]["refinement"].get("merged_ids")
    assert rows[4]["selected"] and rows[2]["exclusion"] == "人工排除，不在本版"
    assert updated["refinement"]["merged"] == 0 and not updated["refinement"].get("stale")
    rows[3].update(selected=False, exclusion="手工确认排除")
    reverted = apply(client, url, updated["revision"], items=rows, undo=True)["items"]
    assert reverted[3]["exclusion"] == "手工确认排除" and reverted[1]["selected"]
    assert not reverted[0]["selected"] and all("refinement" not in x for x in reverted)


def test_prior_confirmation_and_explicit_restore_override_automatic_choices(client, evaluator):
    url, card = seed()
    with SessionLocal() as db:
        job = db.get(GenerationJob, card["job_id"])
        rows = jobs.card_of(job, "coverage")["items"]
        rows[1].update(selected=False, exclusion="原先不测试")
        rows[4].update(suggested="待确认", unclear=True, confirm_new=True)
        jobs.save(job)
        db.commit()
    rows[1].update(selected=True, exclusion="")
    rows[5].pop("exclusion")  # An omitted field must not clear a saved human exclusion.
    result = apply(client, url, 3, items=rows)
    assert result["items"][1]["selected"] and result["items"][4]["selected"]
    assert result["items"][5]["exclusion"] == "已人工排除"
    assert not result["refinement"]["merged"] and not result["refinement"]["pending"]
    assert apply(client, url, result["revision"]) == result


def test_edited_point_does_not_inherit_old_automatic_exclusion(client, evaluator):
    url, _ = seed()
    result = apply(client, url, 3)
    rows = result["items"]
    rows[1]["point"] = "人工补充了独立场景"
    saved = apply(client, url.removesuffix("/refine"), 4, items=rows)
    assert saved["refinement"]["stale"] and saved["items"][1]["refinement"]["stale"]
    assert not saved["items"][1].get("exclusion")
    restored = apply(client, url, saved["revision"], undo=True)
    assert restored["items"][1]["point"] == "人工补充了独立场景"
    assert not restored["items"][1]["selected"]


def test_withdrawn_merge_target_marks_its_dependents_stale(client, evaluator):
    url, _ = seed()
    rows = apply(client, url, 3)["items"]
    rows[0].update(selected=False, exclusion="不采用该版本")
    saved = apply(client, url.removesuffix("/refine"), 4, items=rows)
    assert saved["items"][1]["refinement"]["stale"]
    restored = apply(client, url, saved["revision"], undo=True)
    assert restored["items"][0]["exclusion"] == "不采用该版本"
    assert restored["items"][1]["selected"] and not restored["items"][1].get("exclusion")


def test_reject_partial_or_edited_text_without_rematching(client, evaluator):
    url, card = seed()
    items = deepcopy(card["items"])
    items[0]["point"] = "尚未重新匹配"
    assert client.post(url, json={"items": items, "revision": 3}).status_code == 409
    assert client.post(url, json={"items": items[1:], "revision": 3}).status_code == 422
    with SessionLocal() as db:
        assert jobs.card_of(db.get(GenerationJob, card["job_id"]), "coverage") == card


def test_concurrent_review_wins_during_evaluation(client, evaluator):
    url, card = seed()
    evaluate = evaluator.evaluate

    def concurrent_review(*args):
        # Another request can save between the read and the final revision check.
        rows = deepcopy(card["items"])
        rows[0]["exclusion"] = "保留并发修改"
        apply(client, url.removesuffix("/refine"), 3, items=rows)
        return evaluate(*args)

    evaluator.evaluate = concurrent_review
    assert client.post(url, json={"revision": 3}).status_code == 409
    with SessionLocal() as db:
        current = jobs.card_of(db.get(GenerationJob, card["job_id"]), "coverage")
        assert current["revision"] == 4 and current["items"][0]["exclusion"] == "保留并发修改"
        assert not current.get("refinement")


def test_real_refinement_sections_task_dates_and_restore(client):
    from app.models import Attachment

    url, original = seed()
    names = ("禅道任务 飞进停车对接", "禅道任务 前端", "富士智能接口.docx")
    with SessionLocal() as db:
        job = db.get(GenerationJob, original["job_id"])
        job.title = "停车场对接"
        job.state["confirmed"] = dict(
            selected_scopes=["车牌查费和停车场对接"],
            answers=[dict(question="车位数是否展示", answer="前端暂不呈现")])
        for name in names:
            doc = name.endswith("docx")
            file = Attachment(filename=name, stored_path="example", uploaded_by=job.owner,
                              extracted_text="3.2.1人员管理\n人员编号" if doc else "期望上线时间 20250729",
                              source_type="upload" if doc else "zentao_task")
            db.add(file)
            db.flush()
            job.state["attachment_ids"].append(file.id)
        rows = jobs.card_of(job, "coverage")["items"]
        rows[0].update(point="停车场对接按标准功能完成车牌查费、缴费、出场全流程", source=names[0])
        rows[1].update(point="按标准功能完成车牌查费、缴费、出场", source=names[1])
        rows[2].update(point="验证字段编码返回正确", source=names[2] + " · 字符 1–15 · 第 2 行")
        rows[3].update(point="车位数据落库并展示")
        rows[4].update(point="接口请求方式为POST")
        rows[6].update(point="同一编号重复提交不产生重复缴费", source=names[2])
        snapshot = deepcopy(rows)
        jobs.save(job)
        db.commit()
    card = apply(client, url, 3)
    a = [r["refinement"] for r in card["items"]]
    assert a[0]["system"] == a[1]["system"] == "飞进" and a[1]["duplicate_of"] == "T01"
    assert a[2]["decision"] == "范围外" and a[3]["decision"] == "待确认"
    assert a[4]["decision"] == "仅参考" and a[5]["decision"] == "已排除"
    assert a[6]["priority"] == "P0" and not card["items"][6]["selected"]
    assert card["refinement"]["retained"] == 3
    again = apply(client, url, card["revision"], items=card["items"])
    assert again["revision"] == card["revision"]
    apply(client, url, again["revision"], undo=True)
    with SessionLocal() as db:
        job = db.get(GenerationJob, original["job_id"])
        assert jobs.card_of(job, "coverage")["items"] == snapshot and job.status == "coverage"
