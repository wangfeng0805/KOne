"""Read only the released product-review evidence from temporary test databases."""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import EnterpriseSource, FeatureSpec
from app.services import design_graph as dg, figma, regression_suggestions as hints, visual_review
from test_design_graph import archive, fetch, frame
from test_prd_publication import another, approve, edit, engine, materials, no_embeddings, project, ref, submit


def job():
    confirmed = dict(hierarchy=dict(product="商品系统"), meta=dict(version="v1"))
    return SimpleNamespace(id="task", title="", owner="qa", status="coverage",
                           state=dict(library_id=1, attachment_ids=[], confirmed=confirmed,
                                      delegation=dict(sources=["knowledge"])))


def test_release_scopes_frozen_prototype_and_rejects_old_picks(engine, project, materials, monkeypatch):
    _, post, _ = project
    story, *_ = materials
    image = "1" * 32
    with Session(engine) as db:
        section = dict(id="1:2", type="SECTION", name="订单", children=[
            frame("1:3", "下单", "1:4"), frame("1:4", "支付确认")])
        dg.store_image(db, image, 1, 1, figma._graph(section, {}, "privatefile", "1:2", "A"))
        dg.bind(db, 1, "1:4", "评审模块", image_id=image)
        anchor = archive(db, fetch(frame("1:9", "入口", "1:4"), key="privatefile", version="A")).id

    def shared(db):
        from app.services.knowledge_acl import reader
        return dg.report(db, 1, archive_id=anchor, product="商品系统", version="v1", for_job=True,
                         user=reader(db, "qa"))["candidates"]

    submit(post, story, ref())
    newer = edit(engine, "~~~mermaid\nflowchart TD\nA[新下单] --> B[新支付]\n~~~")
    with Session(engine) as db:
        dg.bind(db, 1, "1:4", "未评审模块", image_id=image)
        db.commit()
    approve(post, story)
    task, card = job(), dict(items=[])
    with Session(engine) as db:
        src = db.query(EnterpriseSource).one()
        assert db.get(FeatureSpec, 1).status == "draft"
        sid = src.id
        assert [d["id"] for d in hints.preview(db, task, card)["documents"]] == [sid]
        with monkeypatch.context() as m:
            m.setattr(dg, "report", lambda *a, **kw: pytest.fail("不能重算原型"))
            m.setattr(visual_review, "approved_graphs", lambda *a: pytest.fail("不能读取实时配图"))
            result = hints.preview(db, task, card, source_id=sid, internal=True)
        assert "新支付" not in str(result) and "未评审模块" not in str(result)
        item = next(i for i in result["suggestions"] if i["kind"] == "原型跳转")
        assert item["module"] == "评审模块" and "支付确认" in item["point"] and "url" not in item
        proof = item["_regression"]
        assert proof["sources"] == [(sid, src.revision)]
        hints.check(db, task, proof)
        assert [(c["module"], c["_pins"]) for c in shared(db)] == [("评审模块", proof["sources"])]
        src.allow_ai = False
        db.flush()
        assert not shared(db) and not hints.preview(db, task, card)["documents"]
        with pytest.raises(HTTPException) as denied:
            hints.check(db, task, proof)
        assert denied.value.status_code == 409
        src.allow_ai = True
        src.revision += 1
        db.get(FeatureSpec, 1).status = "verified"
        db.flush()
        assert not shared(db) and not hints.preview(db, task, card)["documents"]

    second = another(post)
    submit(post, second, newer)
    edit(engine, "新工作稿")
    approve(post, second)
    with Session(engine) as db:
        assert not shared(db)
        with pytest.raises(HTTPException) as stale:
            hints.check(db, task, proof)
        assert stale.value.status_code == 409
        result = hints.preview(db, task, card, source_id=sid)
        assert result["total"] == 1 and "新支付" in str(result) and "支付确认" not in str(result)
        task.state["delegation"]["sources"] = []
        with pytest.raises(HTTPException) as denied:
            hints.preview(db, task, card, source_id=sid)
        assert denied.value.status_code == 403


def test_only_structured_reviewed_edges_count_for_same_body(engine, project, materials):
    _, post, _ = project
    story, *_ = materials
    with Session(engine) as db:
        key = next(visual_review.resources(db, db.get(FeatureSpec, 1)))["key"]
        row = db.get(visual_review.Reading, key)
        row.approved = dict(label="确认", text="支付 → 已完成", nodes=[], edges=[])
        db.commit()
    submit(post, story, ref())
    with Session(engine) as db:
        row = db.get(visual_review.Reading, key)
        row.approved = dict(row.approved, nodes=[dict(id="1", label="支付"), dict(id="2", label="已完成")],
                            edges=[dict(source="1", target="2")])
        db.commit()
    approve(post, story)
    with Session(engine) as db:
        src = db.query(EnterpriseSource).one()
        sid, rev = src.id, src.revision
        assert hints.preview(db, job(), dict(items=[]), source_id=sid)["total"] == 0
    second = another(post)
    submit(post, second, ref())
    approve(post, second)
    with Session(engine) as db:
        assert db.get(EnterpriseSource, sid).revision > rev
        result = hints.preview(db, job(), dict(items=[]), source_id=sid)
        assert result["total"] == 1 and "已完成" in str(result)
