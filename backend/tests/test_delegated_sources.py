"""Per-task authorization applies to all generations and renewals of a matrix."""
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from test_coverage_matrix import matrix as coverage_db


@pytest.mark.parametrize("sources", [[], ["knowledge"], ["database"], ["database", "knowledge"], None])
def test_task_sources_are_independent(coverage_db, sources, monkeypatch):
    from app.services import matrix

    coverage, db = coverage_db
    job = SimpleNamespace(id="delegated", owner="qa",
                          state=dict(library_id=1, attachment_ids=[1], confirmed={}, message=""))
    if sources is not None:
        job.state["delegation"] = dict(employee="kasiqa", sources=sources)
    use_db = sources is None or "database" in sources
    use_rules = sources is None or "knowledge" in sources
    searches = []
    def lookup(*args, **kwargs):
        searches.append(True)
        return [{"id": "source", "text": "未获授权的用户不可上传图片"}]

    monkeypatch.setattr(matrix.enterprise, "retrieve", lookup)
    monkeypatch.setattr(matrix.enterprise, "resolve", lookup)
    if not use_db:
        monkeypatch.setattr(matrix.advice, "compare", lambda *a, **k: pytest.fail("database disabled"))

    card = matrix.draft_card(db, job, coverage.build_coverage)
    assert bool(searches) is use_rules
    assert any(row["case_id"] == 42 for row in card["items"]) is use_db
    assert any(row["suggestions"] for row in card["items"]) is use_rules
    searches.clear()
    rows = card["items"] + [{"id":"new-1", "point":"仅允许管理员上传图片"}]
    updated = matrix.review(db, job, card, rows, refresh=True)
    assert bool(searches) is use_rules
    assert (updated[-1]["case_id"] == 42) is use_db
    if not use_rules:
        assert matrix.evidence(db, job, ["source"], strict=False) == {}
        with pytest.raises(HTTPException, match="知识库"):
            matrix.evidence(db, job, ["source"])
        assert not searches
    if not use_db:
        with pytest.raises(HTTPException, match="历史用例"):
            matrix.check_reference(db, job, {"id":42, "revision":1})


def test_no_implicit_history_in_drafts_or_tools(coverage_db, monkeypatch):
    from app.agent import tools, loop

    coverage, db = coverage_db
    def forbidden(*args, **kwargs):
        pytest.fail("unexpected case search")
    monkeypatch.setattr(tools.case_svc, "search", forbidden)
    monkeypatch.setattr(tools.advice, "compare", forbidden)
    ctx = tools.TurnContext(db, "qa", 1, None, database=False)
    assert "error" in tools.dispatch(ctx, "get_case", '{"case_id":42}')
    assert "error" in tools.dispatch(ctx, "search_cases", '{"query":"上传"}')
    tools.propose_cases(ctx, [{"title": "仅允许管理员上传图片"}])
    assert ctx.drafts[0]["similar"] == []
    assert not ctx.seen
    monkeypatch.setattr(loop, "chat_client", lambda: None)
    events = list(loop.run_chat(db, "qa", "上传", uuid4().hex, 1, None, card_action={"_database":False}))
    assert "未授权" in "".join(e["text"] for e in events if e["type"] == "token")


@pytest.mark.parametrize("stage", ["analyze", "question", "confirm_generation"])
def test_disabled_tools_are_not_sent_to_model(coverage_db, monkeypatch, stage):
    from app.agent import loop
    _, db = coverage_db
    names = set()
    def complete(*args, **kwargs):
        names.update(t["function"]["name"] for t in kwargs["tools"])
        message = SimpleNamespace(content="回答", tool_calls=[])
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    monkeypatch.setattr(loop, "chat_client", lambda: object())
    monkeypatch.setattr(loop.gateway, "complete", complete)
    list(loop.run_chat(db, "qa", "上传", uuid4().hex, 1, None,
                       card_action={"type": stage, "_database": False}))
    assert "final_answer" in names and not names.intersection({"get_case", "search_cases"})
