"""AC07. Pin the evidence sent per batch and verify the final assertion at admission."""

import json
from types import SimpleNamespace as NS

import pytest

from app.ai_platform import gateway
from app.db import SessionLocal
from app.models import Attachment, DraftReceipt, GenerationJob
from app.services import jobs
from test_core import client
from test_delegate import detail
from test_jobs import story_fixture, turn


COUNTS = "整卡转赠后剩余次数保持不变"
EXCEPTION = "例外：冻结次卡禁止整卡转赠"
END = "应在订单列表显示支付状态"
ACCEPT = "/api/drafts/accept"


@pytest.fixture
def prepared(client, monkeypatch, request):
    key = story_fixture("整卡转赠")
    body = "。".join([EXCEPTION, "无关资料乙", *(f"查询发票记录{i}" for i in range(5)), END])
    host = getattr(request, "param", "")
    if host:
        body += f"\n【UI图文字识别】\n主机地址 {host}"
    with SessionLocal() as db:
        (first,) = db.get(GenerationJob, key).state["attachment_ids"]
        source = db.get(Attachment, first)
        source.extracted_text = "无关资料甲。\n## 验收标准\n" + COUNTS + "。"
        extra = Attachment(
            filename="规则.txt",
            source_type="upload",
            stored_path="fixture",
            extracted_text=body,
            uploaded_by="admin",
        )
        db.add(extra)
        db.commit()
        other = extra.id

    def extract(*a, documents, **kw):
        rows = []
        for sid, quote in [(first, COUNTS), *((other, f"查询发票记录{i}") for i in range(5)), (other, END)]:
            title, text = documents[sid]
            pos = text.index(quote)
            rows.append(
                dict(
                    point=quote,
                    source=title,
                    action="新增",
                    selected=True,
                    dimension="功能",
                    _citation=[sid, pos, pos + len(quote)],
                )
            )
        if host:
            # A previously confirmed summary may repeat the address without its OCR marker.
            rows[-1].update(
                point=f"主机地址 {host.upper()}",
                source=f"配置 · 第 3 行 · 主机地址 {host}",
                expected=f"核对 {host}",
                _citation=[other, text.index(host), len(text)],
            )
        return rows

    monkeypatch.setattr(jobs, "build_coverage", extract)
    with monkeypatch.context() as initial:
        initial.setattr(jobs.loop, "run_chat", lambda *a, **kw: iter(()))
        turn(
            client,
            job_id=key,
            attachment_ids=[other],
            message="仅用已授权账号",
            design_sources=["no_database"],
        )
    _, (scope,) = turn(client, job_id=key, card_action=dict(type="confirm_generation"))
    assert scope["required_coverage"]["covered"] == 1

    def generate(fit=6):
        attempts, batches = [], []

        def reply(*args, **kw):
            rows = json.loads(args[2].split("测试点清单：\n")[-1].splitlines()[0])
            attempts.append([p["id"] for p in rows])
            if len(rows) > fit:
                raise gateway.ContextLimit(None)
            batches.append((args[2], kw["card_action"], kw["attachment_ids"]))
            yield dict(
                type="card",
                card=dict(
                    type="case_drafts",
                    items=[
                        dict(
                            title=row["point"],
                            point_ids=[row["id"]],
                            precondition="转赠前同一卡剩余 10 次",
                            steps=[dict(step="提交整卡转赠", expected="转赠成功")],
                        )
                        for row in rows
                    ],
                ),
            )

        monkeypatch.setattr(jobs.loop, "run_chat", reply)
        _, cards = turn(
            client,
            job_id=key,
            card_action=dict(type="confirm_coverage", revision=scope["revision"], items=scope["items"]),
        )
        result = next(c for c in cards if c["type"] == "case_drafts")
        assert result["attachment_ids"] == [first, other]
        return result, batches, attempts

    return key, generate


def test_only_scoped_evidence_reaches_each_generation_batch(prepared):
    key, generate = prepared
    card, batches, attempts = generate()
    assert list(map(len, attempts)) == [6, 1]
    first, last = batches
    assert first[1]["_scope_task_id"] == key
    assert EXCEPTION in first[1]["_point_evidence"] and COUNTS in first[1]["_point_evidence"]
    assert END not in str(first)
    assert END in last[1]["_point_evidence"]
    assert EXCEPTION not in str(last) and COUNTS not in str(last)
    for prompt, action, files in batches:
        assert "无关资料" not in str((prompt, action))
        assert "仅用已授权账号" in prompt and files == card["attachment_ids"]
    assert {s["part_index"] for s in card["items"][0]["source_links"]} == {0, 1}
    assert {s["part_index"] for s in card["items"][-1]["source_links"]} == {1}


def test_capacity_reduces_batch_without_repeating_completed_points(prepared):
    _, generate = prepared
    card, batches, attempts = generate(fit=2)
    assert len(attempts[0]) == 6 and len(batches) >= 4
    assert [d["point_ids"] for d in card["items"]] == [[f"T{i:02}"] for i in range(1, 8)]


@pytest.mark.parametrize("prepared", ["smtp.examp1e.test"], indirect=True)
def test_generation_masks_ocr_repeated_in_confirmed_fields(prepared):
    _, generate = prepared
    card, batches, _ = generate()
    assert len(card["items"]) == 7
    assert "smtp.examp1e.test" not in str(batches).lower()
    assert "待核原图" in str(batches[-1])


def test_skipped_parts_never_supply_cross_document_exceptions(monkeypatch):
    from app.services import matrix, point_evidence

    first = (1, "资料甲", 0, len(COUNTS), COUNTS)
    tail = "未分析同一文档尾部"
    second = (1, "资料甲", len(COUNTS), len(COUNTS) + len(tail), tail)
    third = (2, "资料乙", 0, len(EXCEPTION), EXCEPTION)
    monkeypatch.setattr(matrix, "_windows", lambda *_: [first, second, third])
    monkeypatch.setattr(matrix, "check_source", lambda *_: None)
    row = dict(id="T01", selected=True, point=COUNTS, _citation=[0, 0, len(COUNTS)])
    card = dict(_source_version="approved", items=[row], cursor=1, total_parts=3, skipped_reason="仅处理首段")
    index = point_evidence.Sources(None, NS(state={}), card)
    text, pins = index.batch([row])
    assert COUNTS in text and EXCEPTION not in text and tail not in text
    assert [pin["part_index"] for pin in pins["T01"]] == [0]


def test_address_split_at_reviewed_boundary_and_legacy_manual_card(monkeypatch):
    from app.services import coverage, matrix, point_evidence

    head, tail = "[正文图片1 识别文字]\nsmtp.examp1e", ".test"
    windows = [(1, "图片", 0, len(head), head), (1, "图片", len(head), len(head + tail), tail)]
    monkeypatch.setattr(matrix, "_windows", lambda *_: windows)
    monkeypatch.setattr(matrix, "check_source", lambda *_: None)
    monkeypatch.setattr(coverage, "job_sources", lambda *a, **kw: {1: ("图片", head + tail)})
    row = dict(id="T01", selected=True, point="图片地址", _citation=[0, head.index("smtp"), len(head)])
    job = NS(state={"attachment_ids": [1]})
    index = point_evidence.Sources(None, job, dict(_source_version="approved", items=[row], cursor=1))
    assert "smtp" not in index.batch([row])[0]
    legacy = point_evidence.Sources(None, job, {"items": [row]})
    assert legacy.addresses == {"smtp.examp1e.test"} and not legacy.point(row)


@pytest.mark.parametrize("interrupt_tool", [False, True])
def test_real_chat_sends_no_other_documents_and_preserves_completed_tools(
    client, prepared, monkeypatch, interrupt_tool
):
    key, _ = prepared
    calls = []
    batches = []
    scope = next(c for m in detail(client, key)["messages"] for c in m["cards"] if c["type"] == "coverage")

    def intercept(provider, scene, **opts):
        assert scene == "kasiqa.generate" and opts["tools"]
        transcript = opts["messages"]
        calls.append(json.dumps(transcript, ensure_ascii=False))
        if transcript[-1]["role"] == "tool":
            if interrupt_tool and len(batches) == 1:
                raise gateway.ContextLimit(None)
            name, params = "final_answer", dict(card_intent="case_drafts", answer="请审核")
        else:
            rows = json.loads(transcript[-1]["content"].split("测试点清单：\n")[-1].splitlines()[0])
            batches.append([row["id"] for row in rows])
            if interrupt_tool and len(batches) == 1:
                rows = rows[:1]
            name = "propose_cases"
            params = dict(
                cases=[
                    dict(
                        title="检查" + row["point"],
                        point_ids=[row["id"]],
                        steps=[dict(step="核对", expected=row["point"])],
                    )
                    for row in rows
                ]
            )
        tool = NS(id="example", function=NS(name=name, arguments=json.dumps(params)))
        return NS(choices=[NS(message=NS(content="", tool_calls=[tool]))])

    monkeypatch.setattr(jobs.loop, "chat_client", lambda: object())
    monkeypatch.setattr(jobs.loop, "scene_client", lambda client, scene: client)
    monkeypatch.setattr(gateway, "complete", intercept)
    _, cards = turn(
        client,
        job_id=key,
        card_action=dict(type="confirm_coverage", revision=scope["revision"], items=scope["items"]),
    )
    saved = next(c for c in cards if c["type"] == "case_drafts")
    assert [d["point_ids"] for d in saved["items"]] == [[f"T{i:02}"] for i in range(1, 8)]
    assert saved["assertion_coverage"]["covered"] == 1
    assert len(saved["attachment_ids"]) == 2
    assert len(batches[0]) == 6 and len(batches) == (4 if interrupt_tool else 2)
    assert all("T01" not in batch for batch in batches[1:])
    assert all("无关资料" not in call and "仅用已授权账号" in call for call in calls)
    assert all(COUNTS in call and EXCEPTION in call and END not in call for call in calls[:2])
    assert all(COUNTS not in call and EXCEPTION not in call for call in calls[2:])
    assert END in calls[-1]


def test_assertion_cannot_be_forged_and_is_recomputed_after_manual_edit(client, prepared):
    key, generate = prepared
    result, _, _ = generate()
    draft = result["items"][0]
    summary = result["assertion_coverage"]
    assert summary["total"] == 1 and summary["covered"] == 0
    (missing,) = summary["missing"]
    assert missing["text"] == COUNTS and missing["point_id"] == "T01"
    assert missing["rule_id"] and missing["revision"] and missing["part_index"] == 0
    assert missing["step_index"] is None and not missing["covered"]
    entry = dict(draft, point_ids=["T07"], assertions=[dict(missing, covered=True)])
    for expected in (
        "转赠成功",
        "剩余次数减少",
        "同一卡剩余 8 次",
        "未满足整卡转赠后剩余次数保持不变",
        "剩余次数不变；仅剩 8 次",
        "剩余次数不变；同一卡剩余次数变为 8 次",
        "剩余次数不变；剩余次数增加",
    ):
        entry["steps"] = [dict(step=COUNTS, expected=expected)]
        denied = client.post(ACCEPT, json=dict(job_id=key, drafts=[entry]))
        assert denied.status_code == 409, denied.text
        assert "T01" in denied.text
    for step in ("提交部分转赠", "转赠部分次数", "模拟整卡转赠失败"):
        entry["steps"] = [dict(step=step, expected="同一卡剩余次数不变")]
        denied = client.post(ACCEPT, json=dict(job_id=key, drafts=[entry]))
        assert denied.status_code == 409 and "T01" in denied.text
    with SessionLocal() as db:
        assert not db.query(DraftReceipt).filter_by(job_id=key).count()
    entry["steps"] = [
        dict(step="提交转赠", expected="转赠成功"),
        dict(step="重新打开同一卡", expected="同一卡剩余次数不变"),
    ]
    accepted = client.post(ACCEPT, json=dict(job_id=key, drafts=[entry]))
    assert accepted.is_success, accepted.text
    saved = next(c for m in detail(client, key)["messages"] for c in m["cards"] if c["type"] == "case_drafts")
    assert saved["assertion_coverage"] == dict(total=1, covered=1, missing=[])
    (proof,) = saved["items"][0]["assertions"]
    assert proof["point_id"] == "T01" and proof["step_index"] == 1
    assert proof["covered"] and proof["expected"] == "同一卡剩余次数不变"


def test_explicit_same_count_is_acceptable_evidence():
    from app.services import draft_assertions

    steps = [
        dict(step="提交整卡转赠", expected="转赠成功"),
        dict(step="用接收方账号查看同一卡", expected="同一卡剩余次数为 10 次"),
    ]
    assert draft_assertions._matches(COUNTS, steps, "转赠前同一卡剩余 10 次") == 1
