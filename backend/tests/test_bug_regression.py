"""A defect log is evidence. Only reviewed expectations may drive a regression."""
from io import BytesIO

import pytest
from openpyxl import load_workbook

from test_core import client
from test_bugs import FACTS, REF, URL, transport
from test_jobs import turn
from app.agent import loop
from app.db import SessionLocal
from app.models import Attachment
from app.services import bugs, doc_parser


@pytest.mark.parametrize("steps", [
    "[步骤]连续提交 [实际结果]扣款两次 [预期结果]扣款一次",
    "<p>复现步骤：连续提交</p><p>实际错误：扣款两次</p><p>正确预期：扣款一次</p>",
    "<p>[Steps] 连续提交</p><p>[Actual Result] 扣款两次</p><p>[Expected Result] 扣款一次</p>",
])
def test_bug_sections(steps):
    facts = bugs._facts({"steps": steps})
    assert [facts[k] for k in ("steps", "actual", "expected")] == ["连续提交", "扣款两次", "扣款一次"]


def test_bug_evidence_stays_out_of_rules_and_export_tracks_project(client, transport, monkeypatch):
    key = dict(REF, project="回归客户/售票")
    preview = client.post("/api/bugs/preview", json=key).json()
    # The file manifest and download use test_bugs' in-memory ZenTao transport.
    log = "扣款两次，订单被重复支付"
    monkeypatch.setattr(doc_parser, "parse_file", lambda *_: ("", log))
    source = client.post("/api/bugs/source", json=dict(
        key, confirmed=True, facts=preview["facts"], files=preview["files"],
    )).json()
    reviewed_id, log_id = source["attachment_ids"]
    with SessionLocal() as db:
        assert db.get(Attachment, log_id).extracted_text == log

    received = []
    def fake_chat(*args, **kwargs):
        received.append(kwargs["attachment_ids"])
        if kwargs["card_action"]["type"] == "confirm_generation":
            yield {"type": "card", "card": {"type": "case_drafts", "items": [{
                "title": "支付重试只扣一次", "point_ids": ["T01"], "precondition": "订单已支付",
                "steps": [{"step": FACTS["steps"], "expected": FACTS["expected"]}],
            }]}}

    monkeypatch.setattr(loop, "run_chat", fake_chat)
    job, _ = turn(client, new_job=True, project=key["project"], **source)
    _, cards = turn(client, job_id=job, card_action={"type": "confirm_generation"})
    matrix = cards[0]
    points = matrix["items"]
    assert FACTS["expected"] in points[0]["point"]
    assert all(FACTS["actual"] not in p["point"] for p in points)
    assert received == [[reviewed_id]]
    _, cards = turn(client, job_id=job, card_action={
        "type": "confirm_coverage", "items": points, "revision": matrix["revision"],
    })
    assert received[-1] == [reviewed_id]
    refs = next(c["items"] for c in cards if c["type"] == "references")
    assert {item["attachment_id"] for item in refs} == {reviewed_id, log_id}
    drafts = next(c["items"] for c in cards if c["type"] == "case_drafts")
    assert drafts[0]["attachment_ids"] == source["attachment_ids"]
    for bad in ("", "预期结果：扣款两次", "实际结果：扣款两次"):
        changed = dict(drafts[0], steps=[{"step": FACTS["steps"], "expected": bad}])
        rejected = client.post("/api/drafts/accept", json={"job_id": job, "drafts": [changed]})
        assert rejected.status_code == 422, rejected.text
    payload = {"job_id": job, "drafts": drafts}
    response = client.post("/api/drafts/accept", json=payload)
    assert response.status_code == 200, response.text
    cid, = response.json()["created"]
    assert client.post("/api/drafts/accept", json=payload).json()["created"] == []
    case = client.get(f"/api/cases/{cid}").json()
    assert {a["source_type"] for a in case["attachments"]} == {"zentao_bug", "zentao_file"}
    assert case["bug_ids"] == "BUG-123" and case["requirement_ids"] == "#485"
    for ref in (URL, "BUG-123"):
        prior = client.post("/api/bugs/preview", json=dict(key, url=ref)).json()["linked"]
        assert [item["id"] for item in prior] == [cid]

    for project, tags in [("回归客户/其他", ["线上漏测"]), (key["project"], [])]:
        assert client.post("/api/cases", json=dict(
            title="排除", projects=[project], tags=tags, bug_ids="BUG-1230",
        )).status_code == 200
    filters = dict(library_id=1, customer="回归客户", project=key["project"], tags=["线上漏测"])
    listing = client.get("/api/cases", params=filters).json()["items"]
    assert [item["id"] for item in listing] == [cid]
    export = client.get("/api/cases/export", params=filters)
    assert export.status_code == 200
    header, values = load_workbook(BytesIO(export.content)).active.values
    row = dict(zip(header, values))
    assert row["用例编号"] == cid
    assert row["相关Bug"] == "BUG-123" and row["研发需求ID"] == "#485"
    assert row["标签"] == "线上漏测" and row["适用项目"] == key["project"]
    assert FACTS["expected"] in row["预期"] and FACTS["actual"] not in row["预期"]


def test_reject_labelled_actual_in_expected(client, transport):
    for expected in ("预期结果：扣款两次", "[期望] 扣款两次"):
        response = client.post("/api/bugs/source", json=dict(
            REF, facts=dict(FACTS, expected=expected), confirmed=True,
        ))
        assert response.status_code == 422, response.text
    # A negation is a legitimate assertion.
    assert client.post("/api/bugs/source", json=dict(
        REF, facts=dict(FACTS, expected="不应扣款两次"), confirmed=True,
    )).status_code == 200
