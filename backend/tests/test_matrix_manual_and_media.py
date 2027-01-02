"""Manual test point deletion, step attachment persistence, and product rule rich media."""
from fastapi import HTTPException
import pytest

from app.db import SessionLocal
from app.models import Attachment
from app.services import jobs, matrix
from test_core import client


def test_manual_point_can_be_deleted_and_keeps_step_attachments(client, tmp_path):
    img = tmp_path / "step.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
    with SessionLocal() as db:
        att = Attachment(
            uploaded_by="admin", source_type="upload", filename="step.png",
            mime="image/png", size=img.stat().st_size, stored_path=str(img),
        )
        db.add(att)
        db.flush()
        job = jobs.create(db, "admin", "矩阵补录删除测试", "coverage", [])
        job.state["library_id"] = 1
        job.state["confirmed"] = {"hierarchy": {"product": "停车系统"}, "meta": {}}
        card = {
            "type": "coverage",
            "revision": 1,
            "cursor": 1,
            "total_parts": 1,
            "items": [{
                "id": "T01", "rule_id": "R01", "source": "需求原文", "dimension": "功能",
                "point": "原提取测试点", "action": "新增", "selected": True,
                "candidates": [], "case_ids": [], "evidence_ids": [],
            }],
        }
        jobs.append(job, "覆盖矩阵", [card])
        db.commit()
        jid, aid = job.id, att.id

    try:
        with SessionLocal() as db:
            job = jobs.load(db, "admin", jid)
            card = jobs.card_of(job, "coverage")
            # 1. Add a manual point with a step attachment and save.
            saved = matrix.review(db, job, card, [
                dict(card["items"][0], attachment_ids=[]),
                dict(id="new-1", point="人工补录测试点", operation="1. 打开页面\n2. 核对截图",
                     action="新增", selected=True, case_ids=[], evidence_ids=[], attachment_ids=[aid]),
            ], revision=1, refresh=True)
            assert len(saved) == 2
            manual = saved[1]
            assert manual["id"] == "T02" and manual["manual"] is True and manual["attachment_ids"] == [aid]
            card["items"] = saved
            card["revision"] = 2

            # Display hydrates attachment metadata for preview/copy.
            view = matrix.display(db, job, card)
            assert view["items"][1]["attachments"][0]["filename"] == "step.png"

            # 2. Deleting an original extracted point (T01) is still forbidden.
            with pytest.raises(HTTPException) as exc:
                matrix.review(db, job, card, [manual], revision=2, refresh=True)
            assert exc.value.status_code == 422

            # 3. Deleting the saved manual point (T02) succeeds.
            after_delete = matrix.review(db, job, card, [card["items"][0]], revision=2, refresh=True)
            assert [p["id"] for p in after_delete] == ["T01"]
    finally:
        with SessionLocal() as db:
            if j := db.get(jobs.GenerationJob, jid):
                db.delete(j)
            if a := db.get(Attachment, aid):
                db.delete(a)
            db.commit()
