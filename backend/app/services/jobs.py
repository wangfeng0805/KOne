"""Durable analysis snapshots. All transitions and draft receipts share the caller's transaction."""
from time import monotonic
from uuid import uuid4

from ..ai_platform import gateway, interrupts, tracing

from fastapi import HTTPException
from sqlalchemy.orm.attributes import flag_modified

from ..agent import loop
from ..agent.tools import TurnContext, ask_user_decision
from ..domain.cards import card_of
from ..domain.enums import JobStatus, MatrixAction, RUNNING_JOB_STATUSES
from ..models import Attachment, GenerationJob, RatingImage, User
from . import advice, bugs, cases, credential_guard, decision_scope, design_assist, job_process, matrix, process_sources, scope
from . import delegation as delegated_work
from . import review_files, task_materials, zentao
from .coverage import build_coverage, coverage_prompt, ExtractionFailed

RUNNING = RUNNING_JOB_STATUSES
RETRYABLE = (JobStatus.FAILED, JobStatus.INTERRUPTED)


def mark_interrupted(db, job, *, process=None):
    from .audit import record
    job.status = JobStatus.INTERRUPTED
    progress = job.state.get("coverage_progress")
    drafts = job.state.get("generated")
    detail = (f"已处理 {progress['cursor']}/{progress['total_parts']} 段资料。" if progress else
              f"已保存 {len(drafts)} 条草稿。" if drafts else "")
    reason = f"已中断。{detail}点击「继续处理」可从上次保存的位置继续。"
    if job.state.get("delegation"):
        job.state["delegation"]["reason"] = reason
    append(job, reason, process=process)
    record(db, job.owner, "中断测试任务", job.id, detail)
    tracing.snapshot(db, job, "中断测试任务", {"result": reason}, kind="action")
    return reason


def rating_images(db, job_ids):
    """Batch-load only IDs for conversations the caller has already authorized."""
    result = {}
    if job_ids:
        rows = db.query(RatingImage.job_id, RatingImage.id).filter(RatingImage.job_id.in_(job_ids))
        for key, image_id in rows.order_by(RatingImage.id):
            result.setdefault(key, []).append(image_id)
    return result


def _legacy_story_prompt(text, card):
    return (bool(text) and text.startswith(f"请基于禅道需求 #{card['story']['id']}「")
            and "再批量生成测试用例。\n研发需求ID：" in text)


def _story_prompt(card, note):
    # Build from successfully read sources, never from all offered/checked tasks.
    if _legacy_story_prompt(note, card):
        note = note.partition("\n补充要求：")[2]
    story = card["story"]
    tasks = {t["url"]: t["id"] for t in card.get("tasks", []) if t.get("url")}
    lines = [f"请基于禅道研发需求「{story['title']}」和已读取的资料，先确认归属菜单、版本与待定问题，再批量生成测试用例。",
             f"研发需求（Story）#{story['id']}：{story['url']}"]
    for source in card.get("taskSources", []):
        if source["source_type"] == "zentao_task" and source["status"] == "ok":
            url = source["url"]
            tid = tasks.get(url)
            if not tid and (ref := zentao.work_item(url)):
                tid = ref[1]
            label = f"#{tid}" if tid else ""
            lines.append(f"研发任务（Task）{label}：{url}")
    for key, label in (("prd_doc", "PRD 文档"), ("design_doc", "研发设计文档")):
        if card["meta"].get(key):
            lines.append(f"{label}：{card['meta'][key]}")
    if note:
        lines.append("补充要求：" + note)
    return "\n".join(lines)


def _restore_story(job, card):
    # Normalize old snapshots in memory. Viewing the conversation never writes to the database.
    state = job.state
    zentao.clean_document_fields(card.get("meta"))
    zentao.clean_document_fields((state.get("confirmed") or {}).get("meta"))
    original = state.get("message", "")
    if _legacy_story_prompt(original, card):
        state["message"] = _story_prompt(card, original)
        for msg in state["messages"]:
            if msg["role"] == "user" and msg["text"] == original:
                msg["text"] = state["message"]
                break
    for msg in state["messages"]:
        for item in msg["cards"]:
            if item["type"] == "decision_card":
                zentao.clean_document_fields(item.get("meta"))
            elif item["type"] == "case_drafts":
                for draft in item["items"]:
                    zentao.clean_document_fields(draft)
    for draft in state.get("generated", []):
        zentao.clean_document_fields(draft)


def load(db, owner, job_id, lock=False, *, authorize=True, task_read=False):
    query = db.query(GenerationJob).filter_by(id=job_id, owner=owner)
    if lock:
        query = query.with_for_update()
    job = query.first()
    if not job:
        raise HTTPException(404, "任务不存在")
    if lock and not task_read and job.state.get("task_read_run"):
        raise HTTPException(409, "正在读取关联任务，请等待完成或先取消读取")
    if authorize and job.state.get("delivery_review"):
        delegated_work.check_access(db, job)
    if authorize:
        credential_guard.check_job(job)
    if authorize and job.state.get("input_version"):
        verify_files(db, owner, job.state["attachment_ids"])
    story = card_of(job, "zentao_story")
    if story:
        _restore_story(job, story)
    elif job.state.get("bug_id") and "bug_file_ids" not in job.state and len(job.state["attachment_ids"]) > 1:
        # Older jobs stored the reviewed source and supporting files together.
        ids = job.state["attachment_ids"]
        files = {aid for aid, in db.query(Attachment.id).filter(
            Attachment.id.in_(ids), Attachment.uploaded_by == owner, Attachment.source_type == "zentao_file"
        )}
        job.state["bug_file_ids"] = [aid for aid in ids if aid in files]
        job.state["attachment_ids"] = [aid for aid in ids if aid not in files]
    return job


def admission_ids(job: GenerationJob) -> list[int]:
    """Files shown as references and copied on acceptance, including defect evidence."""
    return job.state["attachment_ids"] + job.state.get("bug_file_ids", [])


def create(db, owner, title, status, ids):
    job = GenerationJob(id=uuid4().hex, owner=owner, title=title[:256], status=status,
                        state={"attachment_ids": ids, "messages": []})
    db.add(job)
    return job


def save(job):
    flag_modified(job, "state")


def append(job, text, cards=(), role="bot", *, process=None):
    for card in cards:
        card["job_id"] = job.id
    message = {"role": role, "text": text, "cards": list(cards), "files": [], "steps": []}
    if process:
        message["process"] = process_sources.store(job, process)
        # A stopped attempt or a reuse-only outcome may have no card. Preserve
        # its stage when a later retry moves the job to another step.
        if not cards:
            stage = job.state.get("stage")
            if job.status == "coverage":
                message["case_step"] = 5  # Recheck references before generating again.
            elif stage in ("analyze", "confirm_generation", "confirm_coverage"):
                message["case_step"] = {"analyze": 3, "confirm_generation": 4, "confirm_coverage": 6}[stage]
            elif job.state.get("personal_story") or job.state.get("delegation"):
                message["case_step"] = 1
    job.state.setdefault("messages", []).append(message)
    save(job)


def story_job(db, owner, result, job=None):
    story = result["story"]
    title = f"#{story['id']} {story['title']}"
    if job is None:
        job = create(db, owner, title, "tasks", result["attachment_ids"])
    else:
        job.title = title[:256]
        job.state["attachment_ids"] = result["attachment_ids"]
    card = dict(result, type="zentao_story", taskSources=[], _phase="confirm",
                _taskChecked=[t["id"] for t in result["tasks"]])
    append(job, job.title, [card])
    return job


STORY_REQUIRED = "请先读取禅道研发需求（Story）编号或链接，再补充资料并分析。"


def require_source(job):
    if not (card_of(job, "zentao_story") or card_of(job, "local_prd")
            or job.state.get("bug_id") or job.state.get("delivery_review")):
        raise HTTPException(422, STORY_REQUIRED)


def verify_files(db, owner, ids):
    files = db.query(Attachment).filter(Attachment.id.in_(ids), Attachment.uploaded_by == owner).all()
    if len(files) != len(set(ids)):
        raise HTTPException(403, "附件不存在或无权使用")
    credential_guard.check_files(files)
    by_id = {a.id: a for a in files}
    return [by_id[i] for i in dict.fromkeys(ids)]


def _answer_text(value):
    return "、".join(value) if isinstance(value, list) else value


def prepare(db, owner, body, *, automatic=False):
    from .audit import record
    action = {k:v for k,v in (body.card_action or {}).items() if not k.startswith("_")}
    linked = {}
    kind = action.get("type", "analyze")
    if body.new_job and body.job_id:
        raise HTTPException(422, "新需求不能沿用旧任务编号")
    if kind == "analyze":
        try:
            project = next(iter(scope.normalize([body.project], projects=True)), "")
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    if body.job_id:
        job = load(db, owner, body.job_id, lock=True)
        require_source(job)
    else:
        # Only verified defect regressions start outside the Story reader.
        files = verify_files(db, owner, body.attachment_ids)
        if (kind != "analyze" or not any(a.source_type == "zentao_bug" for a in files)
                or any(a.source_type not in ("zentao_bug", "zentao_file") for a in files)):
            raise HTTPException(422, STORY_REQUIRED)
        # Keep logs and screenshots for traceability without treating a failure as a rule.
        sources = [a for a in files if a.source_type == "zentao_bug"]
        job = create(db, owner, sources[0].filename, "tasks", [a.id for a in sources])
        job.state["bug_file_ids"] = [a.id for a in files if a.source_type == "zentao_file"]
    state = job.state
    delegation = state.get("delegation")
    if delegation:
        delegation.pop("reason", None)
        if kind == "analyze":
            if body.design_sources or body.library_id != state["library_id"]:
                raise HTTPException(409, "委派任务的资料范围已固定，请按原范围继续")
            if not automatic:
                body = body.model_copy(update={"message": "\n".join(filter(None, (delegation["note"], body.message)))})
    expected = {"analyze": "tasks", "confirm_generation": "decision",
                "confirm_coverage": "coverage"}
    retry = kind == "retry"
    allowed = RETRYABLE if retry else (expected.get(kind),)
    if job.status not in allowed:
        raise HTTPException(409, "任务状态已变化，请重新打开任务")
    if kind != "analyze":
        task_materials.check(db, job)
    resumed = retry and job.status == JobStatus.INTERRUPTED
    if retry:
        kind = state.get("stage")
        if kind in ("confirm_generation", "confirm_coverage"):
            verify_files(db, owner, state["attachment_ids"])
            matrix.check_source(db, job, state.get("coverage_progress") or {})
        if kind == "confirm_coverage":
            matrix.ensure_current(db, job, card_of(job, "coverage"))
        if kind not in expected:
            raise HTTPException(409, "请从原任务重新读取需求")
    elif kind == "analyze":
        story = card_of(job, "zentao_story")
        if story:
            if review_files.pending(story):
                raise HTTPException(409, "请先处理所需附件，或跳过剩余附件")
            extras = set(body.attachment_ids) - set(state["attachment_ids"])
            if any(a.source_type not in ("", "upload") for a in verify_files(db, owner, extras)):
                raise HTTPException(409, "不能混入其他需求的资料")
            state["attachment_ids"] = list(dict.fromkeys(state["attachment_ids"] + body.attachment_ids))
            if any(s["source_type"] == "yuque" and (s["status"] != "ok" or s.get("scan_error"))
                   for s in story["sources"] + story["taskSources"]):
                raise HTTPException(409, "语雀文档尚未读取完整，已暂停分析")
            story["_phase"] = "done"
            if not story["taskSources"]:
                story["_taskChecked"] = []
        local = card_of(job, "local_prd")
        if local:
            # 只信任上传时写入的资料确认卡。普通聊天携带附件或伪造卡片不能创建任务。
            if body.library_id != state["library_id"] or body.attachment_ids != state["attachment_ids"]:
                raise HTTPException(409, "本次上传的 PRD 与用例库已固定，请重新打开任务核对资料")
            verify_files(db, owner, state["attachment_ids"])
            local["_phase"] = "done"
            bug_id = None
            message = "请基于上传的 PRD 分析测试需求，先确认归属、版本和测试范围。"
            if body.message:
                message += "\n补充要求：" + body.message
        else:
            bug_id = bugs.source_bug(db,owner,state["attachment_ids"],library_id=body.library_id or 1,project=project)
            if not story and not bug_id:
                raise HTTPException(422, STORY_REQUIRED)
            message = _story_prompt(story, body.message) if story else body.message or job.title
        state.update(message=message, library_id=body.library_id or 1,
                     module_id=body.module_id, project=project, bug_id=bug_id)
        if body.design_sources is not None:
            state["design_sources"] = body.design_sources
        if body.skill_ids:
            state["skill_ids"] = body.skill_ids
    elif kind == "confirm_generation":
        action = dict(action, project=state.get("project",""))
        requested_ids = body.attachment_ids or action.get("attachment_ids") or []
        extras = [aid for aid in requested_ids if aid not in state["attachment_ids"]]
        if extras:
            if state.get("delivery_review"):
                raise HTTPException(409, "评审锁定资料不支持临时增补文档")
            uploaded = verify_files(db, owner, extras)
            if any(a.source_type not in ("", "upload") for a in uploaded):
                raise HTTPException(409, "不能混入其他需求的资料")
            state["attachment_ids"] = list(dict.fromkeys(state["attachment_ids"] + extras))
            docs = task_materials.read(db, task_materials.files_for(db, owner, state["attachment_ids"]))
            state["input_version"] = task_materials.revision(docs)
            action["meta"] = {**(action.get("meta") or {}),
                              **zentao.attachment_documents(uploaded, action.get("meta") or {})}
        cases.prepare_documents(action.get("meta") or {})
        decision = card_of(job, "decision_card")
        if extras and decision is not None:
            decision["attachment_ids"] = list(state["attachment_ids"])
        story = card_of(job, "zentao_story")
        if story:
            action["meta"] = {**(action.get("meta") or decision["meta"]),
                              "requirement_ids": f"#{story['story']['id']}"}
        decision_scope.apply(action, decision)
        if delegation and "pending_ids" in decision:
            decision_scope.delegated_answers(action, decision)
            state["decision_rules"] = [
                decision["answer_rules"][a["id"]] for a in action["answers"]
                if a["id"] in decision.get("answer_rules", {})
                and a["answer"] == _answer_text(decision["_answers"].get(a["id"]))
            ]
        from . import required_coverage
        required_coverage.review_answers(action, decision, automatic=automatic)
        decision["_requiredAnswerIds"] = list(action.get("_reviewed_answers", {}))
        state["confirmed"] = action
        shortlist = action.get("shortlist", [])
        if not isinstance(shortlist, list) or len(shortlist) > 3 or any(not isinstance(k, str) for k in shortlist):
            raise HTTPException(422, "请最多选择 3 条产品规则作为矩阵候选")
        matrix.evidence(db, job, [*shortlist, *state.get("decision_rules", [])])
        multi = {q["id"] for q in decision.get("questions", []) if q.get("multi")}
        answers = {a["id"]: (str(a.get("answer") or "").split("、") if a["id"] in multi else a.get("answer"))
                   for a in action.get("answers", [])}
        decision.update(_submitted=True, _note=action.get("custom_note", ""),
                        _answers=answers, _ignoredScopes=action["ignored_scopes"],
                        _ignoredQuestionIds=action["ignored_question_ids"],
                        _selectedScopes=action.get("selected_scopes", []))
        for key in ("hierarchy", "meta"):
            decision[key] = action.get(key) or decision[key]
    else:
        verify_files(db, owner, state["attachment_ids"])
        card = card_of(job,"coverage")
        points = matrix.review(db, job, card, action.get("items", []), action.get("revision"))
        if card.get("cursor",0) < card.get("total_parts",0):
            card["skipped_reason"] = matrix.validate_text(action,"skipped_reason")
            if not card["skipped_reason"]:
                raise HTTPException(422,"请先分析剩余资料，或明确说明跳过原因")
        matrix.ensure_current(db, job, dict(card, items=points))
        if state.get("bug_id"):
            actor = db.query(User).filter_by(username=owner).one()
            for point in points:
                if point["selected"] and point["action"] == MatrixAction.REUSE:
                    for ref in point["references"]:
                        if ref["id"] not in linked:
                            case = bugs.link_reuse(db,job,ref["id"],ref["revision"],actor)
                            linked[case.id] = case.revision
            for point in points:
                for ref in point["references"]:
                    ref["revision"] = linked.get(ref["id"],ref["revision"])
        card.update(items=points, _submitted=True)
    if delegation and not automatic:
        state["human_before_drafts"] = True
    state["stage"] = kind
    job.status = JobStatus.GENERATING if kind == "confirm_coverage" else JobStatus.ANALYSIS
    label = {"analyze": state["message"], "confirm_generation": "确认需求，分析测试点",
             "confirm_coverage": "确认测试范围，生成草稿"}
    if kind == "confirm_generation" and decision_scope.all_ignored(card_of(job, "decision_card") or {}, state["confirmed"]):
        label[kind] = "确认本次不测试"
    if resumed:
        label[kind] = "继续处理 · " + {"analyze": "需求分析", "confirm_generation": "分析测试点",
                                      "confirm_coverage": "用例生成与自检"}[kind]
    if automatic and kind != "analyze":
        label[kind] = "小卡自动处理 · " + label[kind]
    append(job, label[kind], role="bot" if automatic else "user")
    from ..ai_platform.work_report import DELEGATED_ANALYSIS
    record(db, owner, "提交需求分析" if kind == "analyze" else label[kind], job.id,
           DELEGATED_ANALYSIS if delegation and kind == "analyze" else "")
    if kind == "analyze":
        detail = {"note":state.get("message"),"design_sources":state.get("design_sources"),
                  "sources":(delegation or {}).get("sources"), "attachment_ids":state["attachment_ids"]}
        stage = "提交需求分析"
    elif kind == "confirm_generation":
        detail = {"confirmed":state.get("confirmed"), "decision_card":card_of(job, "decision_card")}
        stage = "确认需求与测试范围"
    else:
        detail = {"coverage":card_of(job, "coverage")}
        stage = "确认测试点与复用选择"
    prefix = "继续处理 · " if resumed else "重试 · " if retry else ""
    tracing.snapshot(db, job, prefix + stage, detail, kind="action",
                     summary="小卡自动处理" if automatic else "人工提交")
    ticket_id = None
    if automatic:
        interrupts.checkpoint()
    else:
        from ..ai_platform import dispatch
        priority = 0 if delegation or action.get("type") in ("retry", "confirm_generation", "confirm_coverage") else 1
        ticket_id = dispatch.enqueue(db, job, priority=priority, personal_role="kasiqa")
    db.commit()
    if linked:
        cases.sync_index(db,list(linked))
    return job.id, ticket_id


def chat_cards(db, job, action, message, emit, *, ocr_addresses=()):
    interrupts.checkpoint()
    state = job.state
    action = dict(action, _scope_task_id=job.id)
    # One self-contained model turn. No residual chat memory across jobs or retries.
    sid = uuid4().hex
    if state.get("delegation") or not matrix.source_allowed(job, "database"):
        action = dict(action, _database=matrix.source_allowed(job, "database"))
        if state.get("delivery_review"):
            action["_review_only"] = True
    references = design_assist.references(db, job, for_model=True)
    guidance = design_assist.guidance(references)
    if guidance:
        message += "\n\n" + guidance
        job_process.mark("整理辅助设计资料", "已加入本轮输入，供选择测试角度。",
                         sources=process_sources.collect(db, job, "context",
                                                         process_sources.knowledge(r["id"] for r in references)))
    if ocr_addresses:
        from ..domain.text_rules import mask_known_addresses
        message = mask_known_addresses(message, ocr_addresses)
        action = mask_known_addresses(action, ocr_addresses)
    cards = []
    try:
        with gateway.evidence(r["id"] for r in references):
            for event in loop.run_chat(db, job.owner, message, sid, state["library_id"], state["module_id"],
                                       attachment_ids=state["attachment_ids"], card_action=action,
                                       skill_ids=state.get("skill_ids")):
                interrupts.checkpoint()
                if event["type"] == "step":
                    emit(event)
                elif event["type"] == "card":
                    cards.append(event["card"])
    except (gateway.CloudFailure, gateway.ContextLimit) as failure:
        if not any(c["type"] == "case_drafts" for c in cards):
            raise
        cards.append({"type":"batch_limit" if isinstance(failure, gateway.ContextLimit) else "cloud_failure",
                      "failure":failure})
    finally:
        loop.clear_session(job.owner, sid)
    return cards


def decision(db, job, emit, files):
    state = job.state
    docs = task_materials.read(db, files)
    manifest = task_materials.describe(docs)
    state["input_version"] = task_materials.revision(docs)
    if docs:
        read = [process_sources.document(job, d.id) for d in docs if d.text]
        job_process.mark("读取任务资料", f"已读取 {len(read)} 份，需补齐 {manifest['blocked']} 份。",
                         warning=bool(manifest["blocked"]), sources=process_sources.collect(db, job, "read", read))
    if manifest["blocked"]:
        ctx = TurnContext(db=db, user=job.owner, library_id=state["library_id"],
                          module_id=state["module_id"], attachment_ids=state["attachment_ids"])
        ask_user_decision(ctx, "资料未读全，请先补齐原文")
        card = ctx.decision_card
        card.update(materials=manifest, attachment_ids=state["attachment_ids"], project=state.get("project",""))
        return "decision", "资料未读全，请按缺失范围补充同版资料后重新读取。", [card]
    if "knowledge" in design_assist.selections(state) and "design_passage_ids" not in state:
        emit({"type": "step", "label": "匹配公司知识库"})
        ids = design_assist.match(db, job, files)
        job_process.mark("匹配公司知识库", f"已匹配 {len(ids)} 条辅助设计资料。",
                         sources=process_sources.collect(db, job, "match", process_sources.knowledge(ids)))
        state["design_passage_ids"] = ids
        save(job)
        db.commit()
    message = state["message"]
    if state.get("delegation"):
        message += ("\n本次由小卡受托分析。请返回需求确认卡，优先用已读取原文核实事实，"
                    "避免重复询问明确的规则。只对缺少依据、互相冲突或必须由人取舍的问题列出选项。"
                    "不要默认用户已同意某个选项，不要先生成草稿。"
                    "表格与正文图片中的配置参数可直接核对，不代表存在可编辑的页面、自动切换、到期提醒或外部发送流程。"
                    "优先围绕有明确依据、无需外部操作的配置核验确定范围。不要把未要求的扩展功能变成前置问题。"
                    "图片的域名、地址和易混字符须对照原图，禁止自行纠正或猜测。脱敏标记只用于区分对应关系。")
    warning = ""
    try:
        cards = chat_cards(db, job, {"type": "analyze", "project":state.get("project","")}, message, emit)
    except gateway.ContextLimit:
        warning = "分析请求超过模型容量，已停止发送。请在此核对范围后继续分段分析。"
        cards = []
    card = next((c for c in cards if c["type"] == "decision_card"), None)
    if not card:
        ctx = TurnContext(db=db, user=job.owner, library_id=state["library_id"],
                          module_id=state["module_id"], attachment_ids=state["attachment_ids"])
        ask_user_decision(ctx, "请确认需求归属和测试范围")
        card = ctx.decision_card
    if warning:
        card["input_warning"] = warning
    story = card_of(job, "zentao_story")
    if story:
        card["meta"].update({k: v for k, v in story["meta"].items() if v})
        if not card["hierarchy"]["product"]:
            card["hierarchy"]["product"] = story["story"].get("product") or ""
    documents = zentao.attachment_documents(files, story["meta"] if story else None)
    card["meta"].update({k: v for k, v in documents.items() if v})
    zentao.clean_document_fields(card["meta"])
    task_materials.check(db, job)
    card["materials"] = manifest
    card["attachment_ids"] = state["attachment_ids"]
    card["project"] = state.get("project","")
    card.pop("design_references", None)
    return "decision", "请核对归属、版本和测试范围。", [card]


def display_card(db, job, card):
    if card["type"] == "coverage":
        return matrix.display(db, job, card)
    if card["type"] == "case_drafts" and (card.get("recovery") or card is card_of(job, "case_drafts")):
        from . import draft_assertions
        return draft_assertions.display(db, job, card)
    if card["type"] != "decision_card":
        return card
    # Never replay cached excerpts. Recheck the revision and current access before every response.
    public = dict(card)
    if manifest := card.get("materials"):
        public["materials"] = dict(manifest, items=manifest["items"][:task_materials.PAGE])
        if not card.get("_submitted"):
            try:
                task_materials.check(db, job, allow_incomplete=True)
            except HTTPException as exc:
                if exc.status_code != 409:
                    raise
                public["materials"].update(stale=True)
    public.pop("design_references", None)
    if "design_passage_ids" in job.state and "knowledge" in design_assist.selections(job.state):
        public["design_references"] = design_assist.references(db, job)
    return public


class MissingPoints(Exception):
    pass


def _review(db, job, emit, points, drafts):
    from . import self_review
    from .review_groups import groups
    from .audit import record

    delegated_work.check_access(db, job)
    # Keep the final batch private and durable until all self-checks finish.
    job.status = "reviewing"
    save(job)
    db.commit()
    emit({"type": "step", "label": f"小卡正在自检 {len(drafts)} 条草稿"})
    interrupts.checkpoint()
    removed = self_review.remove_exact_repeats(drafts)
    result = self_review.review(db, job, points, drafts)
    interrupts.checkpoint()
    result["duplicates_removed"] = removed
    result["groups"] = groups(result["issues"])
    delegated_work.check_access(db, job)
    job_process.mark("核对草稿与测试范围",
                     f"检查 {result['checked']} 条，修正 {result['fixed']} 条，提示 {len(result['issues'])} 项。"
                     + ("模型自检未完成，请人工复核。" if result["status"] == "unavailable" else ""),
                     warning=result["status"] in ("attention","unavailable"))
    from ..ai_platform.work_report import record_work
    # Human gates before the first draft are distinct from mandatory final review.
    manual = job.state.get("human_before_drafts", False)
    record_work(db,job.owner,job=job,delegated=True,checked=result["checked"],fixed=result["fixed"],
                issues=len(result["issues"]),unchecked=int(not result.get("model_available", False)),
                autonomous=int(not manual),assisted=int(manual))
    result["acknowledged"] = False
    if result["status"] == "attention":
        job.state["delegation"]["reason"] = f"自检发现 {len(result['groups'])} 组问题，共 {len(result['issues'])} 条提示，请核对后审核草稿。"
    elif result["status"] == "unavailable":
        job.state["delegation"]["reason"] = "已完成基础检查，模型自检未完成，请人工复核草稿。"
    record(db, job.owner, "委派草稿自检", job.id,
           f"{result['status']}，检查 {result['checked']} 条，修正 {result['fixed']} 条，提示 {len(result['issues'])} 项")
    return result


def generate(db, job, emit, *, retry_missing=True):
    from . import draft_assertions, point_evidence, task_materials
    state = job.state
    attachments = admission_ids(job)
    coverage_card = card_of(job, "coverage")
    matrix.ensure_current(db, job, coverage_card)
    points = coverage_card["items"]
    requested = [p for p in points if p["selected"] and p["action"] in ("新增", "补充")]
    ignored = decision_scope.terms(state["confirmed"])
    drafts = state.setdefault("generated", [])
    covered = {pid for draft in drafts for pid in draft["point_ids"]}
    pending = [p for p in requested if p["id"] not in covered]
    sources = point_evidence.Sources(db, job, coverage_card)
    required = draft_assertions.requirements(db, job, coverage_card)
    message = state.get("message", "")
    note = message if state.get("bug_id") else message.partition("\n补充要求：")[2]
    job_process.mark("核对生成范围", f"需生成 {len(requested)} 项，尚待处理 {len(pending)} 项。")
    start, size = 0, 6
    while start < len(pending):
        interrupts.checkpoint()
        task_materials.authorize(db, job)
        batch = [p for p in pending[start:start+size] if p["id"] not in covered]
        if not batch:
            start += size
            continue
        emit({"type": "step", "label": f"生成测试点 {start+1}–{start+len(batch)} / {len(pending)}"})
        enriched = matrix.attach_context(db,job,batch)
        excerpts, links = sources.batch(enriched)
        pins = process_sources.cases(ref for p in enriched for ref in p["references"])
        pins.extend(process_sources.knowledge(r["id"] for p in enriched for r in p["evidence"]))
        for pid, citations in links.items():
            for citation in citations:
                sid, title, *_ = sources.windows[citation["part_index"]]
                role = "关联限制" if citation["role"] == "constraint" else "原文"
                pins.append(process_sources.document(job, sid, title, f"{pid} · {role} · {citation['location']}"))
        job_process.mark("分批处理测试点", f"第 {start+1}–{start+len(batch)} 项，共 {len(pending)} 项。",
                         sources=process_sources.collect(db, job, "context", pins))
        prompt = (("补充要求：" + note + "\n") if note else "") + coverage_prompt(enriched)
        prompt += ("\n按编号对照本批原文和适用例外，每条验收要求必须在对应步骤的预期结果中写明，"
                   "保留原文条件、数值、否定与例外。标题、步骤描述或笼统的操作成功不能替代可核对的预期。")
        prompt += "\n业务规则以确认结果及来源为准。未确认预期不要编造，禁止为范围外的测试点生成用例。"
        if state.get("delegation"):
            prompt += ("\n配置核对类用例以授权环境的生效配置与经确认的源资料对照。"
                       "无依据不得编造配置页面、按钮、读写数据库、命令、日志路径、切换机制、告警或真实外发。"
                       "不要输入、读取、展示或记录凭据原值，脱敏占位符不是实际值，凭据只核对引用关系。"
                       "严禁在用例的步骤、预期里写出已脱敏标识或密钥的编号，不能预期看到占位符。"
                       "只依据资料中明确的条件和可观察结果编写，每一步都有对应预期。")
        from ..ai_platform.gateway import evidence
        with evidence(k for p in batch for k in p.get("evidence_ids", [])):
            action = dict(state["confirmed"], selected_scopes=[p["point"] for p in batch],
                          _point_evidence=excerpts)
            try:
                cards = chat_cards(db, job, action, prompt, emit, ocr_addresses=sources.addresses)
            except gateway.ContextLimit as exc:
                cards = [{"type": "batch_limit", "failure": exc}]
        # Access, source versions or case revisions can change while a tool turn runs.
        task_materials.authorize(db, job)
        matrix.ensure_current(db, job, coverage_card)
        matrix.attach_context(db, job, batch)
        valid = {p["id"] for p in batch}
        for card in cards:
            if card["type"] != "case_drafts":
                continue
            for draft in card["items"]:
                if ignored and (decision_scope.excluded(draft.get("title"), ignored) or any(
                        decision_scope.excluded(step.get(k), ignored)
                        for step in draft.get("steps", []) for k in ("step", "expected"))):
                    continue
                ids = [i for i in draft.get("point_ids", []) if i in valid]
                if not ids and len(batch) == 1 and not (ignored and draft.get("point_ids")):
                    ids = [batch[0]["id"]]
                if not ids or not draft.get("steps"):
                    continue
                draft.update(point_ids=ids, draft_id=uuid4().hex, attachment_ids=attachments)
                draft["source_links"] = [link for pid in dict.fromkeys(ids) for link in links.get(pid, [])]
                draft_assertions.annotate(required, draft)
                confirmed = state["confirmed"].get("meta") or {}
                if confirmed.get("requirement_ids") and (state.get("delivery_review") or not draft.get("requirement_ids")):
                    draft["requirement_ids"] = confirmed["requirement_ids"]
                for key in zentao.DOCUMENT_FIELDS:
                    if key in confirmed:
                        draft[key] = confirmed[key]
                zentao.clean_document_fields(draft)
                draft["projects"] = [state["project"]] if state.get("project") else []
                if state.get("bug_id"):
                    draft.update(bug_ids=f"BUG-{state['bug_id']}", tags=["线上漏测"])
                pins = [p for p in enriched if p["id"] in ids]
                rules = " ".join([p.get(k,"") for p in pins for k in ("point","expected","source","clarification")]
                                  + [s["text"] for p in pins for s in p.get("evidence",[])])
                draft["quality"] = advice.quality(draft, rules)
                drafts.append(draft)
                covered.update(ids)
        save(job)
        db.commit()
        interrupts.checkpoint()
        if cards and cards[-1]["type"]=="cloud_failure":
            raise cards[-1]["failure"]
        if cards and cards[-1]["type"] == "batch_limit" and valid - covered:
            if len(batch) == 1:
                raise cards[-1]["failure"]
            size = max(1, len(batch) // 2)
            job_process.mark("缩小草稿批次", f"上下文不足，改为每批最多 {size} 个测试点，仅重试未完成项。")
            continue
        start += size
    missing = [p["id"] for p in pending if p["id"] not in covered]
    if missing and state.get("delegation") and retry_missing:
        emit({"type": "step", "label": f"小卡正在补齐 {len(missing)} 个遗漏的测试点"})
        job_process.mark("补齐遗漏测试点", f"还剩 {len(missing)} 项，自动重试。")
        tracing.warning("自动重试遗漏测试点", points=missing)
        return generate(db, job, emit, retry_missing=False)
    if missing:
        raise MissingPoints("未生成以下测试点的有效草稿，重试将保留已完成部分：" + "、".join(missing))
    cards = []
    if drafts:
        card = {"type": "case_drafts", "items": drafts, "attachment_ids": attachments}
        if state.get("delegation"):
            matrix.ensure_current(db, job, coverage_card)
            pending_review = [d for d in drafts if not d.get("accepted_case_id") and not d.get("discarded")]
            card["self_review"] = _review(db, job, emit, requested, pending_review)
            # Self-review deduplicates in place. Never rework a human decision.
            kept = {d["draft_id"] for d in pending_review}
            drafts[:] = [d for d in drafts if d.get("accepted_case_id") or d.get("discarded") or d["draft_id"] in kept]
        for draft in drafts:
            draft_assertions.annotate(required, draft)
        gaps = draft_assertions.summarize(card)
        if gaps:
            message = f"有 {len(gaps)} 条必测要求缺少具体预期，请编辑对应步骤后再采纳。"
            job_process.mark("核对草稿断言", message, warning=True)
            if state.get("delegation"):
                state["delegation"]["reason"] = state["delegation"].get("reason", "") + message
        state.pop("generated")
        cards.append(card)
    if state.get("delegation"):
        # Revalidate even the reuse-only points after the final model call.
        matrix.attach_context(db, job, [p for p in points if p["selected"] and
                                        (p.get("references") or p.get("evidence_ids"))])
    matrix.ensure_current(db, job, coverage_card)
    refs = loop.references_card(db, attachments)
    if refs:
        cards.append(refs)
    reused = record_generation(db, job, points, drafts)
    count = sum(not d.get("accepted_case_id") and not d.get("discarded") for d in drafts)
    return (JobStatus.PARTIAL if count < len(drafts) else JobStatus.DRAFTS if drafts else JobStatus.COMPLETED,
            f"已生成 {count} 条待审核草稿，复用 {reused} 个测试点。", cards)


def record_generation(db, job, points, drafts):
    from ..ai_platform.work_report import record_work
    state = job.state
    reused_points = [p for p in points if p["selected"] and p["action"] == MatrixAction.REUSE]
    reused_ids = {key for p in reused_points for key in (p.get("case_ids") or [p.get("case_id")]) if key}
    if reused_points:
        refs = process_sources.cases(ref for p in reused_points for ref in p.get("references", []))
        job_process.mark("复用历史用例", f"已为 {len(reused_points)} 个测试点复用 {len(reused_ids)} 条历史用例。",
                         sources=process_sources.collect(db, job, "reuse", refs))
    record_work(db, job.owner, job=job, delegated=bool(state.get("delegation")), generated=len(drafts), reused=len(reused_ids))
    return len(reused_points)


def _step(db, job, emit):
    state = job.state
    files = verify_files(db, job.owner, state["attachment_ids"])
    if state["stage"] != "analyze":
        task_materials.check(db, job)
    job_process.mark("核对资料", "已核对本轮评审权限，使用本轮锁定资料。" if state.get("delivery_review")
                     else f"本次关联 {len(files)} 份资料，已核对归属。")
    if state.get("decision_rules"):
        matrix.evidence(db, job, state["decision_rules"])
    if state["stage"] == "analyze":
        tracing.snapshot(db, job, "本次分析输入", {"attachments":tracing.inputs(files),
                         "note":state.get("message")}, summary=f"共 {len(files)} 份资料")
        with job_process.operation("分析需求与待确认问题"):
            status, text, cards = decision(db, job, emit, files)
    elif state["stage"] == "confirm_generation" and decision_scope.all_ignored(
            card_of(job, "decision_card") or {}, state["confirmed"]):
        job_process.mark("跳过测试点提取", "本次已忽略全部测试范围。")
        status, text, cards = "completed", "本次已忽略全部测试范围，未生成测试点或用例。", []
    elif state["stage"] == "confirm_generation":
        label = "提取测试点并匹配历史用例" if matrix.source_allowed(job, "database") else "提取测试点"
        emit({"type": "step", "label": label})
        with job_process.operation(label):
            card = state.get("coverage_progress") or matrix.draft_card(db, job, build_coverage)
        if state.get("delegation"):
            # Save only complete windows. The editable card is published once, after resolution.
            while True:
                cursor = card["cursor"]
                state["coverage_progress"] = card
                save(job)
                db.commit()
                interrupts.checkpoint()
                if cursor >= card["total_parts"]:
                    break
                delegated_work.check_access(db, job)
                emit({"type": "step", "label": f"继续分析资料（已处理 {cursor}/{card['total_parts']} 段）"})
                before = len(gateway.pending_runs())
                try:
                    matrix.extend(db, job, card, build_coverage, automatic=True)
                except ExtractionFailed as exc:
                    matrix.failed_attempt(card, exc)
                    matrix.count_usage(card["analysis"], gateway.pending_runs()[before:])
                    card["analysis"].update(status="failed", error=matrix.recovery.REASONS["failed"])
                    break
                if card["cursor"] <= cursor:
                    break
            state.pop("coverage_progress", None)
        cards = [card]
        status, text = "coverage", "请核对规则依据和候选差异，再确认复用或生成范围。"
    else:
        with job_process.operation("处理用例草稿"):
            status, text, cards = generate(db, job, emit)
    return status, text, cards


def reopen_decision(job, card):
    invalid = set(card.pop("answer_rules", {}))
    for key in invalid:
        card["_answers"].pop(key, None)
    card["pending_ids"] = list(dict.fromkeys([*card.get("pending_ids", []), *sorted(invalid)]))
    names = {q["question"] for q in card["questions"] if q["id"] in invalid}
    card["auto_decisions"] = [d for d in card["auto_decisions"] if d["subject"] not in names]
    card["_submitted"] = False
    card.pop("_requiredAnswerIds", None)
    for key in ("decision_rules", "confirmed", "generated", "coverage_progress"):
        job.state.pop(key, None)
    job.status = "decision"


def execute(db, job, emit):
    while True:
        interrupts.checkpoint()
        assigned = job.state.get("delegation")
        # A queued job may have outlived a role change.
        delegated_work.check_access(db, job)
        try:
            started = monotonic()
            with task_materials.bind(db, job):
                status, text, cards = _step(db, job, emit)
            interrupts.checkpoint()
            if turn := db.info.get("worker_turn"):
                turn.check(db)
        except HTTPException as exc:
            pins = job.state.get("decision_rules", [])
            if assigned and pins and exc.status_code == 409 and set(matrix.evidence(db, job, pins, strict=False)) != set(pins):
                # Do not keep retrying an expired decision or let the old drafts survive it.
                decision = card_of(job, "decision_card")
                reopen_decision(job, decision)
                text = "查证时使用的规则已变化，请重新确认相关问题。"
                assigned["reason"] = text
                append(job, text, [decision], process=job_process.finish(
                    "查证依据已变化", "请重新确认相关问题。", "warning"))
                interrupts.seal()
                db.commit()
                emit({"type": "token", "text": text})
                emit({"type": "card", "card": decision})
                break
            if not (assigned and job.state["stage"] == "confirm_coverage" and exc.status_code == 409):
                raise
            # A stale citation cannot be repaired by retrying the same accepted scope.
            db.rollback()
            job = load(db, job.owner, job.id, lock=True)
            card = card_of(job, "coverage")
            card.update(_submitted=False, revision=card.get("revision", 1) + 1)
            job.state.pop("generated", None)
            job.status = "coverage"
            text = str(exc.detail)
            if "重新匹配" not in text and text != matrix.recovery.STALE:
                text += "。请重新匹配后核对测试范围。"
            job.state["delegation"]["reason"] = text
            append(job, text, process=job_process.finish(
                "引用依据已变化", "请重新匹配后核对测试范围。", "warning"))
            interrupts.seal()
            db.commit()
            emit({"type": "token", "text": text})
            emit({"type": "matrix_reopened", "card": matrix.display(db, job, card)})
            break
        job.status = status
        action = None
        if assigned and status in ("decision", "coverage"):
            delegated_work.check_access(db, job)
            with task_materials.bind(db, job), job_process.operation("核对自动处理条件") as progress:
                action, reason = delegated_work.next_action(db, job, cards[0], verify_access=delegated_work.check_access)
                progress["detail"] = "可继续下一阶段。" if action else "需要人工核对，请查看下方提示。"
            delegated_work.check_access(db, job)
            from ..ai_platform.work_report import record_work
            suffix = 'questions' if status == "decision" else 'points'
            card = cards[0]
            pending = set(card.get("pending_ids", []))
            # Include clear, selected points which needed no model adjudication. A card
            # that stopped before resolution has no pending_ids and supplies no sample.
            resolved = len(card.get("auto_decisions", []))
            if status == "coverage" and "pending_ids" in card:
                resolved = sum(1 for row in card["items"] if row.get("selected")
                               and not row.get("exclusion") and row["id"] not in pending)
            record_work(db, job.owner, job=job, delegated=True, **{
                'auto_' + suffix:resolved, 'pending_' + suffix:len(pending)})
            if reason:
                assigned["reason"] = reason
                text = reason
            else:
                text = "小卡已整理需求，继续分析测试点。" if status == "decision" else "小卡已核对测试点，开始生成草稿。"
        result = {c["type"]: c for c in cards}
        if assigned and assigned.get("reason"):
            result["reason"] = assigned["reason"]
        result["result"] = text
        stage_name = {"analyze":"需求分析与澄清", "confirm_generation":"测试点与覆盖矩阵",
                      "confirm_coverage":"用例草稿与自检"}.get(job.state.get("stage"), "阶段结果")
        tracing.snapshot(db, job, stage_name, result, start=started, summary=text)
        append(job, text, cards, process=job_process.job_result(status, cards))
        if action:
            # Commit the submitted card and the next running stage together.
            # Never publish an editable intermediate card or a transient todo.
            from ..schemas import ChatRequest
            try:
                prepare(db, job.owner, ChatRequest(job_id=job.id, card_action=action), automatic=True)
            except HTTPException as exc:
                # Keep a recoverable validation issue on the editable card.
                if exc.status_code not in (409, 422) or job.status != status:
                    raise
                if status == "decision":
                    job.state.pop("confirmed", None)
                    if job.state.get("decision_rules"):
                        reopen_decision(job, cards[0])
                text = str(exc.detail)
                assigned["reason"] = text
                job.state["messages"][-1]["text"] = text
                save(job)
            else:
                emit({"type": "step", "label": text})
                card = cards[0]
                emit({"type": "card", "card": display_card(db, job, card)})
                continue
        interrupts.seal()
        db.commit()
        emit({"type": "token", "text": text})
        for card in cards:
            emit({"type":"card","card":display_card(db, job, card)})
        break


def draft_review(job):
    if not job.state.get("delegation") or job.status not in ("drafts", "partial"):
        return {}
    return (card_of(job, "case_drafts") or {}).get("self_review", {})


def recovery_card(job):
    """Project a failed checkpoint without duplicating drafts in persisted messages."""
    state = job.state
    drafts = state.get("generated")
    if job.status not in RETRYABLE or state.get("stage") != "confirm_coverage" or not drafts:
        return None
    points = (card_of(job, "coverage") or {}).get("items", [])
    requested = [p["id"] for p in points if p.get("selected") and p.get("action") in ("新增", "补充")]
    covered = {pid for d in drafts for pid in d["point_ids"]}
    missing = [pid for pid in requested if pid not in covered]
    if not missing:
        return None
    from . import draft_assertions
    card = dict(type="case_drafts", job_id=job.id, items=drafts, attachment_ids=admission_ids(job),
                recovery=dict(missing=missing, total=len(requested)))
    draft_assertions.summarize(card)
    return card


def draft_map(job):
    checkpoint = recovery_card(job)
    if checkpoint:
        return {d["draft_id"]: d for d in checkpoint["items"]}
    if job.status not in ("drafts", "partial", "completed"):
        raise HTTPException(409, "当前任务没有可审核的草稿")
    card = card_of(job, "case_drafts")
    return {d["draft_id"]: d for d in card["items"]} if card else {}


def reviewed(job):
    remaining = any(not d.get("accepted_case_id") and not d.get("discarded") for d in draft_map(job).values())
    if job.status not in RETRYABLE:
        job.status = "partial" if remaining else "completed"
    save(job)
