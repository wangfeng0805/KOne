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


def test_ai_elaborate_point_returns_structured_steps_and_blocks_secrets(client, monkeypatch):
    import json
    from types import SimpleNamespace as NS
    from app.ai_platform import gateway
    from app.services import llm

    with SessionLocal() as db:
        job = jobs.create(db, "admin", "停车场对接需求", "coverage", [])
        job.state["library_id"] = 1
        job.state["confirmed"] = {"hierarchy": {"product": "停车系统", "module_name": "车道管理"}, "meta": {}}
        jobs.append(job, "覆盖矩阵", [{
            "type": "coverage", "revision": 1, "cursor": 1, "total_parts": 1,
            "items": [{
                "id": "T01", "rule_id": "R01", "source": "需求原文", "dimension": "功能",
                "point": "深富士停车场车道配置保存", "action": "新增", "selected": True,
                "candidates": [], "case_ids": [], "evidence_ids": [],
            }],
        }])
        db.commit()
        jid = job.id

    def fake_complete(*args, **kwargs):
        content = json.dumps({
            "business_object": "停车场车道配置",
            "precondition": "管理员已登录且已开通车道管理权限",
            "steps": [
                {"step": "进入停车场列表，点击车道管理", "expected": "成功进入车道配置页"},
                {"step": "填写车道编号并保存", "expected": "提示保存成功，刷新后数据回显一致"},
            ],
            "clarification": "",
        }, ensure_ascii=False)
        return NS(choices=[NS(message=NS(content=content))])

    try:
        monkeypatch.setattr(llm, "chat_client", lambda: object())
        monkeypatch.setattr(gateway, "complete", fake_complete)
        res = client.post(f"/api/jobs/{jid}/matrix/elaborate", json={
            "revision": 1, "point_id": "T01", "point": "深富士停车场车道配置保存",
        })
        assert res.status_code == 200
        data = res.json()
        assert data["business_object"] == "停车场车道配置"
        assert len(data["steps"]) == 2
        assert "1. 进入停车场列表" in data["operation"]
        assert "2. 提示保存成功" in data["expected"]

        # Revision conflict returns 409.
        assert client.post(f"/api/jobs/{jid}/matrix/elaborate", json={
            "revision": 9, "point_id": "T01", "point": "深富士停车场车道配置保存",
        }).status_code == 409

        # Unredacted secret in input is blocked before calling the model.
        secret = "demo~" + "Abc1234" * 5
        assert client.post(f"/api/jobs/{jid}/matrix/elaborate", json={
            "revision": 1, "point_id": "T01", "point": f"Client Secret: {secret}",
        }).status_code == 409
    finally:
        with SessionLocal() as db:
            if j := db.get(jobs.GenerationJob, jid):
                db.delete(j)
                db.commit()
