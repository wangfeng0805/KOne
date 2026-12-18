"""Durable analysis snapshots. All transitions and draft receipts share the caller's transaction."""
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy.orm.attributes import flag_modified

from ..agent import loop
from ..agent.tools import TurnContext, ask_user_decision
from ..models import Attachment, GenerationJob
from .coverage import build_coverage, coverage_prompt


def load(db, owner, job_id, lock=False):
    query = db.query(GenerationJob).filter_by(id=job_id, owner=owner)
    if lock:
        query = query.with_for_update()
    job = query.first()
    if not job:
        raise HTTPException(404, "任务不存在")
    return job


def create(db, owner, title, status, ids):
    job = GenerationJob(id=uuid4().hex, owner=owner, title=title[:256], status=status,
                        state={"attachment_ids": ids, "messages": []})
    db.add(job)
    return job


def save(job):
    flag_modified(job, "state")


def append(job, text, cards=(), role="bot"):
    for card in cards:
        card["job_id"] = job.id
    job.state["messages"].append({"role": role, "text": text, "cards": list(cards), "files": [], "steps": []})
    save(job)


def card_of(job, kind):
    for msg in reversed(job.state["messages"]):
        for card in msg["cards"]:
            if card["type"] == kind:
                return card
    return None


def story_job(db, owner, result):
    story = result["story"]
    job = create(db, owner, f"#{story['id']} {story['title']}", "tasks", result["attachment_ids"])
    card = dict(result, type="zentao_story", taskSources=[], _phase="confirm",
                _taskChecked=[t["id"] for t in result["tasks"]])
    append(job, job.title, [card])
    return job


def verify_files(db, owner, ids):
    files = db.query(Attachment).filter(Attachment.id.in_(ids), Attachment.uploaded_by == owner).all()
    if len(files) != len(set(ids)):
        raise HTTPException(403, "附件不存在或无权使用")
    return files


def reviewed_points(job, items):
    saved = {p["id"]: p for p in card_of(job, "coverage")["items"]}
    points = []
    for row in items:
        original = saved.pop(row.get("id"), None)
        if not original or row.get("action") not in ("复用", "新增", "补充", "待确认"):
            raise HTTPException(409, "请重新加载当前任务的覆盖矩阵")
        if row.get("selected") and row["action"] == "待确认":
            raise HTTPException(422, "请先确认待定规则")
        if row["action"] == "复用" and not original["case_id"]:
            raise HTTPException(422, "复用需要关联历史用例")
        text = str(row.get("point") or "").strip()
        if not text:
            raise HTTPException(422, "测试点不能为空")
        points.append(dict(original, point=text, selected=bool(row.get("selected")), action=row["action"]))
    if saved or not points:
        raise HTTPException(422, "请提交完整覆盖矩阵")
    if not coverage_prompt(points) and not any(p["selected"] and p["action"] == "复用" for p in points):
        raise HTTPException(422, "请先选择要生成的测试点")
    return points


def prepare(db, owner, body):
    action = body.card_action or {}
    kind = action.get("type", "analyze")
    if body.new_job and body.job_id:
        raise HTTPException(422, "新需求不能沿用旧任务编号")
    if body.job_id:
        job = load(db, owner, body.job_id, lock=True)
    else:
        files = verify_files(db, owner, body.attachment_ids)
        title = files[0].filename if files else body.message.strip()[:80]
        job = create(db, owner, title or "需求分析", "tasks", body.attachment_ids)
    state = job.state
    expected = {"analyze": "tasks", "confirm_generation": "decision",
                "confirm_coverage": "coverage", "retry": "failed"}
    if expected.get(kind) != job.status:
        raise HTTPException(409, "任务状态已变化，请重新打开任务")
    if kind == "retry":
        kind = state["stage"]
    elif kind == "analyze":
        story = card_of(job, "zentao_story")
        if story:
            story["_phase"] = "done"
            if not story["taskSources"]:
                story["_taskChecked"] = []
            extras = set(body.attachment_ids) - set(state["attachment_ids"])
            if any(a.source_type not in ("", "upload") for a in verify_files(db, owner, extras)):
                raise HTTPException(409, "不能混入其他需求的资料")
            state["attachment_ids"] = list(dict.fromkeys(state["attachment_ids"] + body.attachment_ids))
        state.update(message=body.message or job.title, library_id=body.library_id or 1, module_id=body.module_id)
    elif kind == "confirm_generation":
        state["confirmed"] = action
        decision = card_of(job, "decision_card")
        multi = {q["id"] for q in decision.get("questions", []) if q.get("multi")}
        answers = {a["id"]: (str(a.get("answer") or "").split("、") if a["id"] in multi else a.get("answer"))
                   for a in action.get("answers", [])}
        decision.update(_submitted=True, _note=action.get("custom_note", ""),
                        _answers=answers,
                        _selectedScopes=action.get("selected_scopes", []))
        for key in ("hierarchy", "meta"):
            decision[key] = action.get(key) or decision[key]
    else:
        points = reviewed_points(job, action.get("items", []))
        card_of(job, "coverage").update(items=points, _submitted=True)
    state["stage"] = kind
    job.status = "generating" if kind == "confirm_coverage" else "analysis"
    label = {"analyze": state["message"], "confirm_generation": "确认需求，分析测试点",
             "confirm_coverage": "确认测试范围，生成草稿"}
    append(job, label[kind], role="user")
    db.commit()
    return job.id


def chat_cards(db, job, action, message, emit):
    state = job.state
    # One self-contained model turn. No residual chat memory across jobs or retries.
    sid = uuid4().hex
    cards = []
    try:
        for event in loop.run_chat(db, job.owner, message, sid, state["library_id"], state["module_id"],
                                   attachment_ids=state["attachment_ids"], card_action=action):
            if event["type"] == "step":
                emit(event)
            elif event["type"] == "card":
                cards.append(event["card"])
    finally:
        with loop._mem_lock:
            key = f"{job.owner}:{sid}"
            loop._memory.pop(key, None)
            loop._session_files.pop(key, None)
    return cards


def decision(db, job, emit):
    state = job.state
    cards = chat_cards(db, job, {"type": "analyze"}, state["message"], emit)
    card = next((c for c in cards if c["type"] == "decision_card"), None)
    if not card:
        ctx = TurnContext(db=db, user=job.owner, library_id=state["library_id"],
                          module_id=state["module_id"], attachment_ids=state["attachment_ids"])
        ask_user_decision(ctx, "请确认需求归属和测试范围")
        card = ctx.decision_card
    story = card_of(job, "zentao_story")
    if story:
        card["meta"].update(story["meta"])
        if not card["hierarchy"]["product"]:
            card["hierarchy"]["product"] = story["story"].get("product") or ""
    card["attachment_ids"] = state["attachment_ids"]
    return "decision", "请核对归属、版本和测试范围。", [card]


class MissingPoints(Exception):
    pass


def generate(db, job, emit):
    state = job.state
    points = card_of(job, "coverage")["items"]
    pending = [p for p in points if p["selected"] and p["action"] in ("新增", "补充")]
    drafts = state.setdefault("generated", [])
    covered = {pid for draft in drafts for pid in draft["point_ids"]}
    pending = [p for p in pending if p["id"] not in covered]
    for start in range(0, len(pending), 6):
        batch = pending[start:start+6]
        emit({"type": "step", "label": f"生成测试点 {start+1}–{start+len(batch)} / {len(pending)}"})
        prompt = state["message"] + "\n" + coverage_prompt(batch)
        prompt += "\n业务规则以确认结果及来源为准。未确认预期不要编造，禁止为范围外的测试点生成用例。"
        cards = chat_cards(db, job, state["confirmed"], prompt, emit)
        valid = {p["id"] for p in batch}
        for card in cards:
            if card["type"] != "case_drafts":
                continue
            for draft in card["items"]:
                ids = [i for i in draft.get("point_ids", []) if i in valid]
                if not ids and len(batch) == 1:
                    ids = [batch[0]["id"]]
                if not ids or not draft.get("steps"):
                    continue
                draft.update(point_ids=ids, draft_id=uuid4().hex, attachment_ids=state["attachment_ids"])
                drafts.append(draft)
                covered.update(ids)
        save(job)
        db.commit()
    missing = [p["id"] for p in pending if p["id"] not in covered]
    if missing:
        raise MissingPoints("未生成以下测试点的有效草稿，重试将保留已完成部分：" + "、".join(missing))
    cards = []
    if drafts:
        cards.append({"type": "case_drafts", "items": state.pop("generated"),
                      "attachment_ids": state["attachment_ids"]})
    refs = loop._references_card(db, state["attachment_ids"])
    if refs:
        cards.append(refs)
    reused = sum(p["selected"] and p["action"] == "复用" for p in points)
    return ("drafts" if drafts else "completed",
            f"已生成 {len(drafts)} 条待审核草稿，复用 {reused} 个测试点。", cards)


def execute(db, job, emit):
    state = job.state
    verify_files(db, job.owner, state["attachment_ids"])
    if state["stage"] == "analyze":
        status, text, cards = decision(db, job, emit)
    elif state["stage"] == "confirm_generation":
        emit({"type": "step", "label": "提取测试点并匹配历史用例"})
        points = build_coverage(db, job.owner, state["library_id"], state["attachment_ids"],
                                state["confirmed"], state["message"])
        status, text = "coverage", "请核对测试点及已有用例，选择本次生成范围。"
        cards = [{"type": "coverage", "items": points, "attachment_ids": state["attachment_ids"]}]
    else:
        status, text, cards = generate(db, job, emit)
    job.status = status
    append(job, text, cards)
    db.commit()
    emit({"type": "token", "text": text})
    for card in cards:
        emit({"type": "card", "card": card})


def draft_map(job):
    if job.status not in ("drafts", "partial", "completed"):
        raise HTTPException(409, "当前任务没有可审核的草稿")
    card = card_of(job, "case_drafts")
    return {d["draft_id"]: d for d in card["items"]} if card else {}


def reviewed(job):
    remaining = any(not d.get("accepted_case_id") and not d.get("discarded") for d in draft_map(job).values())
    job.status = "partial" if remaining else "completed"
    save(job)
