"""Real matrix actions, local fixtures only. The suggestions must not create library cases."""
from datetime import datetime, timezone
from hashlib import sha256

import pytest
from fastapi import HTTPException

from app.db import SessionLocal
from app.models import ArchiveDocument, Attachment, EnterpriseSource, GenerationJob, TestCase as Case
from app.services import enterprise, jobs, matrix
from test_archive_knowledge import isolate_archive_and_pool
from test_core import client
from test_jobs import story_fixture

FLOW = """```mermaid
flowchart TD
A[领取消费券] -->|领取成功| B[进入券包]
A -->|数量不足| C[弹出提示]
```"""


@pytest.fixture(autouse=True)
def isolate_jobs_and_cases(client, isolate_archive_and_pool):
    models = (GenerationJob, Attachment, Case)
    with SessionLocal() as db:
        before = {m: {i for i, in db.query(m.id)} for m in models}
    yield
    with SessionLocal() as db:
        for model in models:
            db.query(model).filter(model.id.not_in(before[model])).delete(synchronize_session=False)
        db.commit()


def seed(monkeypatch, *, delegation=None):
    monkeypatch.setattr(enterprise, "retrieve", lambda *a, **kw: [])
    job_id = story_fixture("消费券")
    with SessionLocal() as db:
        job = db.get(GenerationJob, job_id)
        job.status = "coverage"
        job.state.update(library_id=1, project="", confirmed=dict(hierarchy={"product":"会员"}))
        if delegation is not None:
            job.state["delegation"] = dict(sources=delegation)
        row = dict(point="领取消费券", id="T01", action="新增", dimension="正常", source="需求",
                   candidates=[], suggestions=[], selected=True, evidence_ids=[], case_ids=[])
        jobs.append(job,"审核", [dict(type="coverage",revision=1,total_parts=1,cursor=1,items=[row])])
        db.commit()
    return job_id,row


def published(body=FLOW, product="会员"):
    stamp = datetime.now(timezone.utc)
    with SessionLocal() as db:
        src = EnterpriseSource(library_id=1,folder="测试",url="https://example.org/"+str(stamp.timestamp()),
                               source="yuque",title="优惠活动",product=product,project="",module="营销",version="",
                               allow_ai=True,status="active",revision=2,updated_by="admin",checked_at=stamp,
                               fingerprint=sha256(("优惠活动\n"+body).encode()).hexdigest())
        db.add(src)
        db.flush()
        doc=ArchiveDocument(library_id=1,source_key=src.url,source_type="yuque",title=src.title,
                            body_text=body,imported_at=stamp,status="verified",promoted_source_id=src.id)
        db.add(doc)
        db.commit()
        return src.id,doc.id


def test_preview_review_and_revocation(client, monkeypatch):
    job_id,row = seed(monkeypatch)
    url = f"/api/jobs/{job_id}/matrix"
    src,doc = published()
    other,_ = published(product="其他产品")
    before = client.post(url+"/regression",json={"revision":1}).json()
    assert src in [d["id"] for d in before["documents"]]
    assert other not in [d["id"] for d in before["documents"]]
    assert client.post(url+"/regression",json={"revision":1,"source_id":other}).status_code==409
    body = {"revision":1,"source_id":src}
    r=client.post(url+"/regression",json=body)
    assert r.status_code==200,r.text
    report=r.json()
    assert report["total"]==2 and report["covered"]==0
    item=next(c for c in report["suggestions"] if c["kind"]=="流程分支")
    added=dict(id="new-test",point=item["point"],action="新增",selected=True,
               regression_pick={"id":item["id"],"source_id":src})
    assert client.post(url,json=dict(items=[row,{**added,"regression_pick":{"id":"forged"}}],revision=1)).status_code==409
    r=client.post(url,json=dict(items=[row,added],revision=1))
    assert r.status_code==200,r.text
    point=r.json()["items"][-1]
    assert point["action"]=="待确认" and point["unclear"] and not point["selected"]
    assert "优惠活动" in point["source"] and "_regression" not in point
    assert client.post(url+"/regression",json=body).status_code==409
    with SessionLocal() as db:
        db.get(EnterpriseSource,src).allow_ai=False
        db.commit()
    with SessionLocal() as db:
        job=jobs.load(db,"admin",job_id)
        card=jobs.card_of(job,"coverage")
        display=matrix.display(db,job,card)["items"][-1]
        assert display["stale_evidence"] and item["point"] not in str(display)
        with pytest.raises(HTTPException):
            matrix.attach_context(db,job,[card["items"][-1]])
    assert client.post(url+"/regression",json=dict(body,revision=2)).status_code==409
    assert client.post(url + "/refine", json={"revision": 2}).status_code == 409
    saved = client.post(url, json=dict(items=[row,display], revision=2))
    assert saved.status_code == 200, saved.text
    assert item["point"] not in str(saved.json())


def test_own_documents_indirect_cases_and_delegated_limits(client,monkeypatch):
    job_id,_=seed(monkeypatch,delegation=["database"])
    with SessionLocal() as db:
        db.add_all([Case(library_id=1,product="会员",module_name="支付",title="消费券抵扣支付"),
                    Case(library_id=1,product="会员",title="消费券支付越权",projects=["保密项目"]),
                    Case(library_id=1,product="会员",title="消费券版本限定",version="V8")])
        db.commit()
    url=f"/api/jobs/{job_id}/matrix/regression"
    res=client.post(url,json={"revision":1}).json()
    assert "消费券抵扣支付" in str(res) and "越权" not in str(res) and "版本限定" not in str(res)
    assert not res["documents"]
    src,_=published()
    assert client.post(url,json={"revision":1,"source_id":src}).status_code==403
    with SessionLocal() as db:
        job=db.get(GenerationJob,job_id)
        job.state.update(delegation={"sources":[]},attachment_ids=[],message=FLOW)
        jobs.save(job)
        db.commit()
    res=client.post(url,json={"revision":1}).json()
    assert res["total"]==2 and "消费券抵扣支付" not in str(res)


def test_locked_delivery_uses_only_frozen_prd_and_evidence(client, monkeypatch):
    from app.services import delivery_review, regression_suggestions, visual_review

    job_id, _ = seed(monkeypatch)
    source_id, _ = published()
    def locked(db, user, *, historical, round_id, **kwargs):
        assert historical and round_id == 2 and user.username == "admin"
        return {"documents": [dict(name="签字版本", revision_id=8, current_prd=FLOW,
                                    visual_evidence="待付款 → 待发货（扣款成功）")]}
    monkeypatch.setattr(delivery_review, "approved_review", locked)
    monkeypatch.setattr(visual_review, "approved_graphs", lambda *a: pytest.fail("不能读取实时配图"))
    monkeypatch.setattr(enterprise, "retrieve", lambda *a, **kw: pytest.fail("不能读取其他来源"))
    with SessionLocal() as db:
        job = jobs.load(db, "admin", job_id)
        job.state["delivery_review"] = dict(project_id=42,story_id=5,round_id=2)
        card = jobs.card_of(job, "coverage")
        preview = regression_suggestions.preview(db, job, card)
        assert not preview["documents"]
        assert preview["total"] == 2
        assert all("签字版本" in s["source"] for s in preview["suggestions"])
        assert "扣款成功" not in str(preview) and "未保存结构化" in str(preview["warnings"])
        card["items"][0]["point"] = preview["suggestions"][0]["point"]
        result = regression_suggestions.preview(db, job, card)
        assert result["covered"] == 1 and result["rate"] == 50
        with pytest.raises(HTTPException) as error:
            regression_suggestions.preview(db, job, card, source_id=source_id)
        assert error.value.status_code == 403


def test_knowledge_rules_without_figma_excerpts_not_in_snapshots(client, monkeypatch):
    job_id, row = seed(monkeypatch, delegation=["knowledge"])
    sid, _ = published()
    text = "领取消费券后满额退款需核对是否退券"
    def semantic(db, owner, lid, query, **kw):
        assert owner == "admin" and lid == 1 and kw["product"] == "会员"
        return [dict(source_id=sid, revision=2, id="section-key", location="第 3 段", title="退款规则",
                     module="退款", text=text)] if kw["limit"] == 6 else []
    monkeypatch.setattr(enterprise, "retrieve", semantic)
    url = f"/api/jobs/{job_id}/matrix"
    res = client.post(url+"/regression",json={"revision":1}).json()
    rule = next(s for s in res["suggestions"] if s["kind"] == "关联规则")
    assert "退款" in rule["point"] and text in rule["reason"] and "第 3 段" in rule["source"]
    pick = dict(id="new-rule", point=rule["point"], regression_pick=dict(id=rule["id"]))
    r = client.post(url,json=dict(revision=1, items=[row,pick]))
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        job = jobs.load(db, "admin", job_id)
        assert text not in str(job.state)
        db.get(EnterpriseSource,sid).revision += 1
        db.commit()
        card = jobs.card_of(job, "coverage")
        assert "退款规则" not in str(matrix.display(db, job, card))


def test_figma_attachment_with_private_and_published_downstream(client, monkeypatch):
    from app.services import design_graph
    from test_design_graph import archive, fetch, frame

    job_id, _ = seed(monkeypatch, delegation=["knowledge"])
    url = f"/api/jobs/{job_id}/matrix/regression"
    with SessionLocal() as db:
        att = Attachment(filename="原型", stored_path="", source_type="figma", uploaded_by="admin")
        hidden = Attachment(filename="他人原型", stored_path="", source_type="figma", uploaded_by="other")
        db.add_all([att, hidden])
        db.flush()
        design_graph.store_attachment(db,att.id,1,fetch(frame("1:1","领券","2:1")))
        design_graph.store_attachment(db,hidden.id,1,fetch(frame("1:1","内部设计","2:1")))
        down = archive(db,fetch(frame("2:1","下单","3:1")),published=True)
        archive(db,fetch(frame("3:1","付款")),published=True)
        job = jobs.load(db,"admin",job_id)
        job.state.update(attachment_ids=[att.id, hidden.id])
        jobs.save(job)
        db.commit()
        sid = down.promoted_source_id
    result = client.post(url,json={"revision":1}).json()
    items = [s for s in result["suggestions"] if s["kind"] == "原型跳转"]
    assert len(items) == 2
    assert "付款" in items[1]["point"] and "_pins" not in str(result) and "内部设计" not in str(result)
    with SessionLocal() as db:
        db.get(EnterpriseSource,sid).allow_ai = False
        db.commit()
    result = client.post(url,json={"revision":1}).json()
    assert not result["suggestions"]


def test_published_feature_recognizes_approved_visual_not_later_draft(client, monkeypatch):
    from app.models import FeatureSpec
    from app.services import feature_prd, regression_suggestions, visual_review

    job_id, _ = seed(monkeypatch)
    stamp = datetime.now(timezone.utc)
    with SessionLocal() as db:
        job = jobs.load(db, "admin", job_id)
        card = jobs.card_of(job, "coverage")
        spec = FeatureSpec(library_id=1,product="会员", name="优惠券退款",
                           status="verified",created_at=stamp, updated_at=stamp)
        db.add(spec)
        db.flush()
        image_url = feature_prd._image_path(spec.id, 1, "a" * 32)
        spec.current_prd = f"![退券流程]({image_url})"
        picture = next(visual_review.resources(db, spec))
        approval = dict(label="退券流程",text="已退款 → 发放原券（仍在有效期）",
                        nodes=[dict(id="A",label="已退款"),dict(id="B",label="发放原券")],
                        edges=[dict(source="A",target="B",condition="仍在有效期")])
        db.add(visual_review.Reading(key=picture["key"],library_id=1,feature_id=spec.id,
                                     approved=approval,extraction={"text":"模型未确认结论"}))
        db.flush()
        title, body = feature_prd.publication(spec)
        source = EnterpriseSource(library_id=1,folder="用例",url="https://example.org/reviewed",
                                  source="yuque",title=title,product="会员",project="",module="",version="",
                                  allow_ai=True,status="active",revision=1,updated_by="admin",checked_at=stamp,
                                  fingerprint=sha256((title+"\n"+body).encode()).hexdigest())
        db.add(source)
        db.flush()
        spec.promoted_source_id = source.id
        db.flush()
        r = regression_suggestions.preview(db, job, card, source_id=source.id)
        assert r["total"] == 1 and "仍在有效期" in str(r)
        assert "模型未确认" not in str(r)
        spec.current_prd += "\n新草稿"
        db.flush()
        with pytest.raises(HTTPException) as exc:
            regression_suggestions.preview(db, job, card, source_id=source.id)
        assert exc.value.status_code == 409
