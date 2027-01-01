"""AC03. Exact owned ranges, non-citable context and adaptive coverage batches."""

import json
from types import SimpleNamespace

import pytest

from app.models import Attachment
from app.services import coverage, jobs, matrix
from test_coverage_matrix import matrix as stored


def work(db, body, second=None):
    db.get(Attachment, 1).extracted_text = body
    ids = [1]
    if second:
        db.add(Attachment(id=3, filename="权利", stored_path="3", uploaded_by="qa", extracted_text=second))
        ids.append(3)
    job = jobs.create(db, "qa", "范围", "coverage", ids)
    job.state.update(library_id=1, confirmed={}, message="")
    db.flush()
    return job


@pytest.mark.parametrize(
    "rule", ["仅管理员可执行整卡转赠", "不得向非本人转赠", "除非已完成实名认证，否则禁止转赠"]
)
def test_hard_boundary_preserves_whole_condition(stored, rule):
    _, db = stored
    body = "前" * 11995 + rule
    job = work(db, body)
    windows = matrix._windows(job, db)
    assert "".join(w[-1] for w in windows) == body
    assert all(body[a:b] == chunk and len(chunk) <= 12000 for _, _, a, b, chunk in windows)
    assert sum(rule in w[-1] for w in windows) == 1
    locations = matrix.part_locations(db, job)
    assert locations[-1]["context"]["before"].endswith("前")
    assert rule in locations[0]["context"]["after"]


def test_exception_attached_and_heading_kept_with_content(stored):
    _, db = stored
    prefix = "正常情况。" * 23
    job = work(db, prefix + "支持转赠。被冻结的卡除外。核对有效期。")
    windows = matrix._windows(job, db)
    assert any("支持转赠。被冻结的卡除外" in w[-1] for w in windows)
    db.get(Attachment, 1).extracted_text = prefix + "## 验收标准\n仅管理员可执行整卡转赠。"
    assert any("## 验收标准\n仅管理员可执行整卡转赠" in w[-1] for w in matrix._windows(job, db))


def test_source_whitespace_keeps_character_coordinates(stored):
    _, db = stored
    body = "\n\n    段首包含缩进。\n" + "字" * 12001 + "\n\n"
    job = work(db, body)
    parts = matrix._windows(job, db)
    assert "".join(w[-1] for w in parts) == body
    assert all(w[-1] == body[w[2] : w[3]] for w in parts)


def test_disallowed_quote_cannot_be_reintroduced_under_a_different_title(stored, monkeypatch):
    _, db = stored
    job = work(db, "整卡转赠。次数转赠。")
    job.state["confirmed"]["ignored_scopes"] = ["次数转赠"]
    model(
        monkeypatch,
        lambda docs: [
            dict(source_id=1, quote="整卡转赠", point="整卡转赠"),
            dict(source_id=1, quote="次数转赠", point="拆分赠送"),
        ],
    )
    card = matrix.draft_card(db, job, coverage.build_coverage)
    assert [p["point"] for p in card["items"]] == ["整卡转赠"]


def test_only_owned_table_rows_are_citable(stored, monkeypatch):
    _, db = stored
    heading = "| 角色 | 操作 |"
    page = "--- 第 1 页 ---\n" + heading + "\n| --- | --- |\n" + "| 会员 | 核对 |\n" * 21
    row = "| 管理员 | 可以转赠 |"
    body = page + "\n--- 第 2 页 ---\n" + row
    job = work(db, body)
    windows = matrix._windows(job, db)
    assert len(windows) == 2
    assert "".join(w[-1] for w in windows) == body
    where = matrix.part_locations(db, job)[1]
    assert where["context"]["header"] == heading
    assert "第 2 页" in where["location"]
    calls = []

    def reply(docs):
        calls.append(docs)
        if len(calls) == 1:
            return [dict(source_id=1, quote="会员 | 核对", point="会员核对")]
        return [dict(source_id=1, quote=q, point=q) for q in (row, heading, row)]

    model(monkeypatch, reply)
    card = matrix.draft_card(db, job, coverage.build_coverage)
    matrix.extend(db, job, card, coverage.build_coverage, automatic=True)
    assert card["cursor"] == 2 and len(calls) == 2
    assert calls[1][0]["context"]["header"] == heading
    assert [r["point"] for r in card["items"]] == ["会员核对", row]
    index, start, end = card["items"][1]["_citation"]
    assert index == 1
    assert windows[1][-1][start:end] == row


@pytest.mark.parametrize("rule", ["支持转赠。被冻结的卡除外。", "可以转赠。但不得转给未成年人。"])
def test_exception_only_sent_with_its_rule_on_continuation(stored, monkeypatch, rule):
    _, db = stored
    body = "正常情况。" * 23 + rule + "核对有效期。"
    job = work(db, body)
    calls = []

    def reply(docs):
        calls.append(docs[0]["text"])
        return [dict(source_id=1, quote=q, point=q) for q in ("正常情况", rule, rule)]

    model(monkeypatch, reply)
    card = matrix.draft_card(db, job, coverage.build_coverage)
    matrix.extend(db, job, card, coverage.build_coverage, automatic=True)
    assert "".join(calls) == body and len(calls) == 2
    assert calls[1].startswith(rule)
    assert [r["point"] for r in card["items"]] == ["正常情况", rule]
    assert card["items"][-1]["_citation"] == [1, 0, len(rule)]


def model(monkeypatch, reply, limit=50):
    monkeypatch.setattr(coverage.llm, "chat_client", lambda: object())

    def docs(kwargs):
        return json.loads(kwargs["messages"][-1]["content"])["sources"]

    def complete(client, key, **kwargs):
        assert len(docs(kwargs)) <= limit
        msg = SimpleNamespace(content=json.dumps(dict(points=reply(docs(kwargs)))))
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

    monkeypatch.setattr(
        coverage.gateway,
        "request_budget",
        lambda client, key, **kw: SimpleNamespace(fits=len(docs(kw)) <= limit),
        raising=False,
    )
    monkeypatch.setattr(coverage.gateway, "complete", complete)


def test_latest_answers_and_ignore_terms(stored):
    _, db = stored
    job = work(db, "整卡转赠。次数转赠。")
    job.state["confirmed"] = dict(
        answers=[dict(question="处理时效", answer="仅限当日")],
        ignored_scopes=["次数转赠"],
        custom_note="仅核对整卡",
    )
    windows = matrix._windows(job, db)
    assert [w[-1] for w in windows[-2:]] == ["处理时效：仅限当日", "仅核对整卡"]
    job.state["confirmed"]["answers"][0]["answer"] = "十分钟内"
    new = matrix._windows(job, db)
    assert new[-2][-1] == "处理时效：十分钟内"
    card = matrix.draft_card(db, job, coverage.build_coverage)
    assert not any("次数转赠" in p["point"] for p in card["items"])


def test_budget_reduces_batch_then_keeps_position(stored, monkeypatch):
    _, db = stored
    job = work(db, "出示凭证", "核对场次")
    calls = []

    def reply(docs):
        calls.append(docs[0]["id"])
        return [dict(source_id=d["id"], point=d["text"], quote=d["text"]) for d in docs]

    model(monkeypatch, reply, limit=1)
    card = matrix.draft_card(db, job, coverage.build_coverage)
    assert card["cursor"] == 1 and calls == [1]
    matrix.extend(db, job, card, coverage.build_coverage, automatic=True)
    assert card["cursor"] == 2 and calls == [1, 3]
    model(monkeypatch, reply, limit=0)
    card = matrix.draft_card(db, job, coverage.build_coverage)
    assert calls == [1, 3] and card["cursor"] == 1
    assert card["items"][0]["fallback_reason"] == "context_limit"
    assert card["parts"][0]["outcome"] == "rule_fallback"


def test_ocr_addresses_hidden_from_payload_across_hard_split_and_table_headers(stored, monkeypatch):
    _, db = stored
    original = (
        "正文允许 host.confirmed.test\n[正文图片1 识别文字]\n"
        + "前" * 11995
        + "smtp.wr0ng.invalid，端口 587。\n"
        + "| imap.wr0ng.invalid | 端口 |\n| --- | --- |\n"
        + "\n".join(f"| 收件设置{i} | 993 |" for i in range(40))
    )
    job = work(db, original)
    calls = []

    def reply(docs):
        (item,) = docs
        calls.append(item)
        return [
            dict(source_id=1, quote=q, point=q)
            for q in ("正文允许", "端口 587", "收件设置39", "smtp.wr0ng.invalid", "imap.wr0ng.invalid")
        ]

    model(monkeypatch, reply)
    card = matrix.draft_card(db, job, coverage.build_coverage)
    while card["cursor"] < card["total_parts"]:
        matrix.extend(db, job, card, coverage.build_coverage, automatic=True)
    outgoing = json.dumps(calls, ensure_ascii=False)
    assert "host.confirmed.test" in outgoing and "端口 587" in outgoing
    assert all(word not in outgoing for word in ("wr0ng", "smtp.", "imap."))
    assert {"header", "before", "after"} <= {k for item in calls for k in item.get("context", {})}
    assert "待核原图" in outgoing
    assert db.get(Attachment, 1).extracted_text == original
    windows = matrix._windows(job, db)
    for p in card["items"]:
        if p.get("rule_fallback"):
            continue
        assert "wr0ng" not in p["point"]
        index, start, end = p["_citation"]
        assert p["point"] == windows[index][-1][start:end]


def test_ocr_address_hidden_in_single_document_and_ignored_rule_not_in_body(stored, monkeypatch):
    _, db = stored
    original = "整卡转赠。次数转赠。\n[正文图片1 识别文字]\nsmtp.wr0ng.invalid\n端口 587"
    job = work(db, original)
    job.state["confirmed"]["ignored_scopes"] = ["次数转赠"]
    calls = []

    def reply(docs):
        calls.extend(docs)
        return [dict(source_id=1, quote=q, point=q) for q in ("端口 587", "smtp.wr0ng.invalid")]

    model(monkeypatch, reply)
    card = matrix.draft_card(db, job, coverage.build_coverage)
    assert len(calls) == 1 and "smtp.wr0ng.invalid" not in str(calls) and "次数转赠" not in str(calls)
    assert card["items"][0]["_citation"] == [0, original.index("端口"), len(original)]
    assert len(card["items"]) == 1


def test_hard_split_does_not_separate_a_two_character_prohibition(stored):
    _, db = stored
    job = work(db, "段" * 11999 + "禁止转赠给未成年人")
    assert matrix._windows(job, db)[-1][-1].startswith("禁止转赠")


def test_ignored_rule_does_not_return_as_a_fallback_fragment_after_a_hard_split(stored):
    _, db = stored
    job = work(db, "前" * 11998 + "次数转赠需短信通知。整卡转赠保留余额。")
    job.state["confirmed"]["ignored_scopes"] = ["次数转赠"]
    card = matrix.draft_card(db, job, coverage.build_coverage)
    matrix.extend(db, job, card, coverage.build_coverage, automatic=True)
    points = [p["point"] for p in card["items"]]
    assert "整卡转赠保留余额" in points
    assert not any("短信通知" in p for p in points)


def test_ocr_fallback_does_not_offer_address_or_leak_cross_segment_fragments(stored):
    _, db = stored
    original = (
        "正文 host.confirmed.test\n[正文图片1 识别文字]\n" + "前" * 11995 + "smtp.wr0ng.invalid，端口 587。"
    )
    job = work(db, original)
    card = matrix.draft_card(db, job, coverage.build_coverage)
    while card["cursor"] < card["total_parts"]:
        matrix.extend(db, job, card, coverage.build_coverage, automatic=True)
    rows = card["items"]
    assert "host.confirmed.test" in str(rows) and "端口 587" in str(rows)
    assert all(word not in str(rows) for word in ("wr0ng", "smtp.", "invalid"))
    last = next(row for row in rows if "端口 587" in row["point"])
    assert last["unclear"] and not last["selected"]
    index, start, end = last["_citation"]
    assert "端口 587" in matrix._windows(job, db)[index][-1][start:end]


def test_ocr_repeated_in_confirmed_scope_and_other_answer_is_not_sent(stored, monkeypatch):
    _, db = stored
    address = "smtp.wr0ng.invalid"
    job = work(db, "正文规则。\n[正文图片1 识别文字]\n" + address + "\n" + "标题。\n" * 30)
    job.state["confirmed"].update(
        selected_scopes=["核对 " + address], answers=[dict(question="核对邮箱", answer=address)]
    )
    calls = []
    monkeypatch.setattr(coverage.llm, "chat_client", lambda: object())

    def reply(client, key, **kwargs):
        calls.append(kwargs["messages"])
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"points":[]}'))])

    monkeypatch.setattr(coverage.gateway, "complete", reply)
    card = matrix.draft_card(db, job, coverage.build_coverage)
    while card["cursor"] < card["total_parts"]:
        matrix.extend(db, job, card, coverage.build_coverage, automatic=True)
    assert len(calls) >= 2 and "待核原图" in str(calls)
    assert address not in str(calls) and address not in str(card["items"])
    assert not any(p["selected"] for p in card["items"] if "待核原图" in p["point"])
