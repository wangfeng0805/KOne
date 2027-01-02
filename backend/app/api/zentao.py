"""禅道需求 → 关联文档（语雀/飞书/Figma/附件）→ 关联研发任务（需测试人员确认）→ 交给 Agent 生成用例。"""
from time import monotonic
from urllib.parse import urlparse
from uuid import NAMESPACE_URL, uuid5

from fastapi import APIRouter, Depends, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..ai_platform import dispatch, interrupts, tracing
from ..config import settings
from ..services.audit import record
from ..db import get_db
from ..services.ai_safety import check_request
from ..models import Attachment, GenerationJob, Library, Operation, User
from ..schemas import DesignSources
from ..services.work_skills import SkillIds
from ..services import jobs, matrix_batches, yuque_browser, yuque_agent, review_files
from ..services import external_docs as ext
from ..services.auth import require_qa
from ..ai_platform.credentials import Credentials
from ..services.zentao import ZentaoClient, ZentaoError, parse_story_url, redact_snapshot

router = APIRouter(prefix="/api", tags=["zentao"])
router.websocket("/integrations/yuque/reader")(yuque_agent.connect)


class StoryReq(BaseModel):
    url: str
    skill_ids: SkillIds = Field(default_factory=list)
    design_sources: DesignSources = Field(default_factory=list)
    request_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    library_id: int = Field(default=1, ge=1)
    note: str = Field(default="", max_length=4000)


class DocumentReq(BaseModel):
    url: str
    job_id: str | None = None


class TasksReq(BaseModel):
    job_id: str | None = None
    base_url: str
    story_id: int
    task_ids: list[int] = Field(default_factory=list)


def _check_base(base_url: str) -> str:
    p = urlparse(base_url)
    if p.scheme not in ("http", "https") or not p.netloc:
        raise HTTPException(400, "禅道地址无效")
    if settings.ZENTAO_ACCOUNT and not settings.ZENTAO_BASE_URL:
        raise HTTPException(400, "请先设置公司禅道 ZENTAO_BASE_URL")
    if settings.ZENTAO_BASE_URL:
        configured = urlparse(settings.ZENTAO_BASE_URL)
        allow = configured.netloc
        if (not allow or p.netloc != allow or p.scheme != configured.scheme
                or p.path.rstrip("/") != configured.path.rstrip("/")):
            raise HTTPException(400, f"仅支持公司禅道地址：{allow}")
    return base_url


def _document_key(url):
    parsed = urlparse(url)
    host = parsed.hostname
    return (parsed.scheme, "yuque.com" if host == "www.yuque.com" else host, parsed.path.rstrip("/"))


def _link_sources(db: Session, user: str, links: list[str], zentao_host: str, kind: str, parent: str, shared=None) -> list[dict]:
    out = []
    for url in Credentials().links(links[:12]):
        interrupts.checkpoint()
        if not url:
            out.append(ext.source_brief(None, source_type="other", title="链接已隔离", url="", status="skipped",
                                        message="链接含配置值，未读取。请补充不含凭据的链接。", parent=parent))
            continue
        host = urlparse(url).netloc
        if host == zentao_host:
            continue
        typ = ext.classify_link(url)
        if typ == "other":
            out.append(ext.source_brief(None, source_type="other", title=url, url=url, status="skipped",
                                        message="暂不支持自动读取此类链接，如需参考请下载后上传", parent=parent))
            continue
        key = _document_key(url)
        if typ == "figma":
            try:
                key = ext.canonical_figma_url(url)
            except ext.SourceError:
                key = None  # fetch_link returns a sanitized failure row.
        deduplicate = typ in ("yuque", "figma") and shared is not None and key is not None
        if deduplicate and key in shared:
            for row in shared[key]:
                parents = row.setdefault("parents", [row["parent"]])
                if parent not in parents:
                    parents.append(parent)
            continue
        rows = ext.fetch_link(db, user, url, kind, parent=parent)
        if deduplicate and rows:
            shared[key] = rows
        out.extend(rows)
    return out


@router.get("/integrations/status")
def integrations(user: User = Depends(require_qa)):
    return {**ext.integration_status(), "zentao_base_url": settings.ZENTAO_BASE_URL,
            "yuque_profile": yuque_browser.enabled(user.username)}


@router.post("/integrations/yuque/login")
def login_yuque(request: Request, user: User = Depends(require_qa)):
    if not request.client or request.client.host not in ("127.0.0.1", "::1"):
        raise HTTPException(403, "请在运行 KasiQA 的 Mac 本机登录语雀")
    try:
        yuque_browser.login(user.username)
    except ext.SourceError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"opened": True}


@router.post("/documents/read", dependencies=[Depends(yuque_agent.select_reader)])
def read_document(body: DocumentReq, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    url = body.url.strip()
    if not Credentials().links([url])[0]:
        raise HTTPException(400, "请提供不含凭据的文档链接")
    parsed = urlparse(url)
    typ = ext.classify_link(url)
    if (typ not in ("yuque", "feishu") or parsed.scheme != "https" or parsed.username
            or (typ == "yuque" and len(parsed.path.strip("/").split("/")) != 3)):
        raise HTTPException(400, "请使用飞书或语雀 HTTPS 文档详情链接")
    if body.job_id:
        job = jobs.load(db, user.username, body.job_id, lock=True)
        card = jobs.card_of(job, "zentao_story")
        if job.status != "tasks" or not card:
            raise HTTPException(409, "仅可在禅道研发需求的资料确认阶段补充文档")
        if any(_document_key(s["url"]) == _document_key(url) for s in card["sources"] if s.get("url")):
            raise HTTPException(409, "当前需求已有这份资料，请查看已有记录")
    source = ext.fetch_link(db, user.username, url, "prd")[0]
    if source["status"] != "ok":
        raise HTTPException(422, source["message"])
    if body.job_id:
        card["sources"].append(source)
        if source.get("attachment_id"):
            card["attachment_ids"].append(source["attachment_id"])
            job.state["attachment_ids"] = list(card["attachment_ids"])
        jobs.save(job)
        record(db, user.username, "补充禅道需求资料", job.id)
        db.commit()
        return {"job_id": job.id, "review": card}
    # Standalone link previews never create an analysis job.
    if source.get("files"):
        raise HTTPException(422, jobs.STORY_REQUIRED)
    att = db.get(Attachment, source["attachment_id"])
    record(db, user.username, "读取文档", source["title"])
    db.commit()
    return {"id": att.id, "kind": att.kind, "filename": att.filename, "source_type": typ,
            "caption": att.caption, "text_length": len(att.extracted_text),
            "preview": att.extracted_text[:240], "url": url}


def _submit_personal(db: Session, job: GenerationJob, *, priority: int = 1) -> dict:
    # 排队凭据和任务一次提交，超出队列上限时一并回滚。
    dispatch.enqueue(db, job, personal_role="kasiqa", origin=yuque_agent.reader_id(), priority=priority)
    db.commit()
    dispatch.pump()
    db.refresh(job)
    return dict(job_id=job.id, status=job.status)


def _queue_story(body: StoryReq, db: Session, user: User) -> dict:
    check_request(user.username, "delegate", body.note)
    if len(body.url) > 2048 or "\x00" in body.url or "\x00" in body.note:
        raise HTTPException(422, "请核对需求地址长度和任务说明中的无效字符")
    info = story_info(body.url)
    if not db.get(Library, body.library_id):
        raise HTTPException(404, "用例库不存在")
    # 按账号和首页请求去重，原始参数独立保存，后续编辑资料不改变重试判断。
    key = uuid5(NAMESPACE_URL, f"kasi:personal-story:{user.id}:{body.request_id}").hex
    options = body.model_dump(exclude={"request_id"})
    job = jobs.create(db, user.username, f"#{info['story_id']} 禅道需求", "reading", [])
    job.id = key
    job.state.update(personal_story=options, library_id=body.library_id, design_sources=body.design_sources,
                     skill_ids=body.skill_ids)
    jobs.append(job, body.note or f"禅道需求 #{info['story_id']}", role="user")
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = jobs.load(db, user.username, key)
        previous = existing.state.get("personal_story") or {}
        if {"skill_ids": [], **previous} != options:
            raise HTTPException(409, "本次请求已提交，请重新发起新任务")
        return dict(job_id=existing.id, status=existing.status)
    # 个人任务没有员工分配记录，借助同一事务的操作记录防止已删除的任务被重复提交。
    action = "首页自行读取需求"
    if db.query(Operation.id).filter_by(actor=job.owner, action=action, target=key).first():
        raise HTTPException(409, "该任务已删除，请重新发起新任务")
    record(db, job.owner, action, key, f"禅道 #{info['story_id']}")
    return _submit_personal(db, job)


@router.post("/zentao/story/{job_id}/retry", status_code=202, dependencies=[Depends(yuque_agent.select_reader)])
def retry_personal_story(job_id: str, db: Session = Depends(get_db), user: User = Depends(require_qa)) -> dict:
    with matrix_batches.edit(job_id):
        job = jobs.load(db, user.username, job_id, lock=True)
        if (job.status not in jobs.RETRYABLE or not job.state.get("personal_story")
                or job.state.get("delegation") or jobs.card_of(job, "zentao_story")):
            raise HTTPException(409, "仅可重试自己测试时尚未读取成功的需求")
        job.status = "reading"
        jobs.append(job, "已提交重新读取需求的请求。")
        record(db, job.owner, "重试自行读取需求", job.id)
        return _submit_personal(db, job, priority=0)


@router.post("/zentao/story", dependencies=[Depends(yuque_agent.select_reader)],
             responses={202: {"description": "已接收首页读取请求"}})
def read_story(body: StoryReq, response: Response,
               db: Session = Depends(get_db), user: User = Depends(require_qa)) -> dict:
    # 只有首页带请求编号。保留助手内手动读取直接返回完整资料的行为。
    if body.request_id is not None:
        response.status_code = 202
        return _queue_story(body, db, user)
    started = monotonic()
    try:
        result = fetch_story(body.url, db, user.username)
    except Exception as exc:
        try:
            number = story_info(body.url)["story_id"]
        except HTTPException:
            raise exc
        tracing.failed_read(db, user.username, number, exc, started)
        raise
    job = jobs.story_job(db, user.username, result)
    tracing.read_snapshot(db, job, jobs.card_of(job, "zentao_story"), started)
    job.state.update(design_sources=body.design_sources, skill_ids=body.skill_ids)
    record(db, user.username, "读取禅道需求", f"任务 {job.id}")
    db.commit()
    return dict(result, job_id=job.id)


def story_info(url):
    try:
        info = parse_story_url(url)
    except ZentaoError as e:
        raise HTTPException(400, str(e)) from e
    _check_base(info["base_url"])
    return info


def fetch_story(url, db, who):
    info = story_info(url)
    try:
        with ZentaoClient(info["base_url"]) as zc:
            s = zc.get_story(info["story_id"], info["execution_id"])
            interrupts.checkpoint()
            if s["id"] != info["story_id"]:
                raise ZentaoError("禅道返回的研发需求编号与输入不一致，请核对 Story 链接")
            spec, verify = ext.html_to_text(s["spec"]), ext.html_to_text(s["verify"])
            head = [f"禅道需求 #{s['id']}：{s['title']}"]
            for label, key in (("所属产品", "product"), ("所属模块", "module"), ("需求状态", "status"),
                               ("所处阶段", "stage"), ("优先级", "pri"), ("类别", "category"), ("关键词", "keywords")):
                if s.get(key) not in (None, "", "/"):
                    head.append(f"{label}：{s[key]}")
            text = "\n".join(head) + f"\n\n## 需求描述\n{spec or '（空）'}"
            if verify and verify not in ("（空）", "(空)"):
                text += f"\n\n## 验收标准\n{verify}"
            ocr = zc.ocr_inline_images(s["spec"] + s["verify"], attachments=s["files"])
            links = ext.extract_links(s["spec"], s["verify"])
            text, s, links = redact_snapshot(text, ocr, s, links)
            story_url = info["url"] or s["url"]
            story_att = ext.save_source(db, who, source_type="zentao_story", kind="attachment",
                                        title=f"禅道需求 #{s['id']} {s['title']}", url=story_url, text=text)
            sources = [ext.source_brief(story_att, source_type="zentao_story", title=story_att.filename, url=story_url)]
            parent = f"需求 #{s['id']}"
            host = urlparse(zc.base).netloc
            sources += _link_sources(db, who, links, host, "prd", parent, {})
            sources[0]["files"] = review_files.zentao_files(s["files"], set())
    except ZentaoError as e:
        raise HTTPException(400, str(e)) from e
    db.flush()
    ok_ids = [x["attachment_id"] for x in sources if x["status"] == "ok" and x["attachment_id"]]
    prd_links = [x["url"] for x in sources if x["status"] == "ok" and x["source_type"] in ("yuque", "feishu")]
    result = {
        "base_url": info["base_url"],
        "story": {k: s[k] for k in ("id", "title", "product", "module", "status", "stage", "pri", "url")} | {"url": story_url},
        "tasks": s["tasks"], "sources": sources, "attachment_ids": ok_ids,
        "meta": {"requirement_ids": f"#{s['id']}", "prd_doc": "；".join(dict.fromkeys(prd_links))},
        "integrations": ext.integration_status(),
    }
    return result


@router.post("/zentao/tasks", dependencies=[Depends(yuque_agent.select_reader)])
def read_tasks(body: TasksReq, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    _check_base(body.base_url)
    job = jobs.load(db, user.username, body.job_id, lock=True) if body.job_id else None
    if job:
        card = jobs.card_of(job, "zentao_story")
        if (job.status != "tasks" or not card or card["_phase"] != "confirm"
                or card["base_url"] != body.base_url or card["story"]["id"] != body.story_id
                or not set(body.task_ids).issubset(t["id"] for t in card["tasks"])):
            raise HTTPException(409, "请重新打开需求并确认其关联任务")
    started = monotonic()
    try:
        result = fetch_tasks(body, db, user.username, job)
    except Exception as exc:
        if job:
            db.rollback()
            tracing.snapshot(db, job, "关联研发任务读取失败",
                             {"task_ids":body.task_ids, "error":tracing.error_info(exc)},
                             kind="error", status="error", start=started, summary=type(exc).__name__)
            db.commit()
        raise
    if job:
        tracing.read_snapshot(db, job, jobs.card_of(job, "zentao_story"), started)
    db.commit()
    return result


def fetch_tasks(body, db, who, job):
    card = jobs.card_of(job, "zentao_story") if job else None
    if len(body.task_ids) > 20:
        raise HTTPException(422, "每次最多读取 20 个任务")
    if not body.task_ids:
        raise HTTPException(400, "请至少勾选一个关联任务")
    sources: list[dict] = []
    tasks_out: list[dict] = []
    shared = {}
    seen_files = {f["file_id"] for s in (card["sources"] if job else []) for f in s.get("files", []) if "file_id" in f}
    try:
        with ZentaoClient(body.base_url) as zc:
            for tid in dict.fromkeys(body.task_ids):
                interrupts.checkpoint()
                try:
                    t = zc.get_task(tid)
                    if job and job.state.get("delegation"):
                        parent_id = t.get("story")
                        if isinstance(parent_id, dict):
                            parent_id = parent_id.get("id")
                        if str(t.get("id")) != str(tid) or (parent_id not in (None, "")
                                                           and str(parent_id) != str(body.story_id)):
                            raise ZentaoError("研发任务与本次需求不匹配，未纳入分析，请核对关联关系")
                except ZentaoError as e:
                    sources.append(ext.source_brief(None, source_type="zentao_task", title=f"任务 #{tid}",
                                                    url=zc.page_url("task", tid), status="failed", message=str(e)))
                    continue
                brief = zc._task_brief(t)
                desc_html = t.get("desc") or ""
                desc = ext.html_to_text(desc_html)
                text = (f"禅道研发任务 #{tid}：{brief['name']}\n关联需求：#{body.story_id}\n"
                        f"任务类型：{brief['type']}\n状态：{brief['status']}\n\n"
                        f"## 任务描述\n{desc or '（空）'}")
                ocr = zc.ocr_inline_images(desc_html, attachments=t.get("files") or [])
                text, brief, links = redact_snapshot(text, ocr, dict(brief, files=t.get("files") or []),
                                                     ext.extract_links(desc_html))
                att = ext.save_source(db, who, source_type="zentao_task", kind="attachment",
                                      title=f"禅道任务 #{tid} {brief['name']}", url=brief["url"], text=text)
                sources.append(ext.source_brief(att, source_type="zentao_task", title=att.filename, url=brief["url"]))
                parent = f"任务 #{tid}"
                sources[-1]["files"] = review_files.zentao_files(brief.pop("files"), seen_files)
                sources += _link_sources(db, who, links, urlparse(zc.base).netloc, "design", parent, shared)
                tasks_out.append(brief)
    except ZentaoError as e:
        raise HTTPException(400, str(e)) from e
    db.flush()
    ok_ids = [x["attachment_id"] for x in sources if x["status"] == "ok" and x["attachment_id"]]
    design_links = [x["url"] for x in sources if x["status"] == "ok" and x["source_type"] in ("yuque", "feishu", "figma")]
    result = {"tasks": tasks_out, "sources": sources, "attachment_ids": ok_ids,
            "meta": {"design_doc": "；".join(dict.fromkeys(design_links))}}

    if job:
        card.update(taskSources=sources, _taskChecked=body.task_ids, _phase="done")
        card["meta"].update(result["meta"])
        card["attachment_ids"] = list(dict.fromkeys(card["attachment_ids"] + ok_ids))
        job.state["attachment_ids"] = card["attachment_ids"]
        jobs.save(job)
    record(db, who, "关联研发任务", str(body.task_ids))
    return result


class ChromeDocument(BaseModel):
    url: str = Field(max_length=1024)
    title: str = Field(default="", max_length=250)
    text: str = Field(min_length=1, max_length=1_000_000)
    job_id: str | None = None


@router.post("/documents/from-chrome")
def from_chrome(body: ChromeDocument, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    """Bind reviewed text to the exact pending source, before model analysis."""
    import re
    url = urlparse(body.url)
    if (url.scheme != "https" or url.netloc not in ("www.yuque.com", "yuque.com")
            or not re.fullmatch(r"/[\w-]+/[\w-]+/[\w-]+/?", url.path)):
        raise HTTPException(400, "需要语雀文档详情地址")
    text = body.text.strip()
    if not text or "\x00" in text or "\x00" in body.title:
        raise HTTPException(422, "请填写有效正文")
    job = jobs.load(db, user.username, body.job_id, lock=True) if body.job_id else None
    kind = "prd"
    if job:
        card = jobs.card_of(job, "zentao_story")
        if job.status != "tasks" or not card:
            raise HTTPException(409, "当前需求已开始分析，请重新读取需求")
        sources = card["sources"] + card["taskSources"]
        target = next((s for s in sources if s["source_type"] == "yuque"
                       and s["status"] == "failed" and s["url"] == body.url), None)
        if not target:
            raise HTTPException(409, "链接与当前任务不匹配或已关联")
        if target in card["taskSources"]:
            kind = "design"
    title = body.title.strip() or (card["story"]["title"] if job else url.path.split("/")[-1])
    att = ext.save_source(db, user.username, source_type="yuque", title=title, url=body.url,
                          kind=kind, text=text)
    if job:
        target.update(ext.source_brief(att, source_type="yuque", title=title, url=body.url,
                                      parent=target.get("parent", "")))
        target.pop("scan_error", None)
        card["attachment_ids"] = [*card["attachment_ids"], att.id]
        job.state["attachment_ids"] = card["attachment_ids"]
        key = "prd_doc" if kind == "prd" else "design_doc"
        links = [s["url"] for s in (card["sources"] if kind == "prd" else card["taskSources"])
                 if s["status"] == "ok" and s["source_type"] in ("yuque", "feishu", "figma")]
        card["meta"][key] = "；".join(dict.fromkeys(links))
        jobs.save(job)
    record(db, user.username, "关联语雀正文", title)
    db.commit()
    if job:
        return {"id": att.id, "source": target, "meta": card["meta"]}
    return {"id": att.id, "kind": kind, "filename": att.filename, "source_type": "yuque",
            "caption": att.caption, "text_length": len(att.extracted_text),
            "preview": att.extracted_text[:240], "url": body.url}


def _retains_text(old: str, new: str) -> bool:
    """Allow added lazy blocks, never silently replace a legacy source with unrelated text."""
    if len(new.strip()) < len(old.strip()):
        return False
    compact = "".join(new.split())
    pos = 0
    for line in old.splitlines():
        needle = "".join(line.split())
        if needle:
            start = compact.find(needle, pos)
            if start < 0:
                return False
            pos = start + len(needle)
    return True


@router.post("/jobs/{job_id}/read-yuque", dependencies=[Depends(yuque_agent.select_reader)])
def refresh_yuque(job_id: str, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    """Retry failed sources and migrate legacy single-screen captures once, before analysis."""
    def pending_card(job):
        card = jobs.card_of(job, "zentao_story")
        if job.status != "tasks" or not card:
            raise HTTPException(409, "只允许补全尚未分析的需求")
        return card

    def needs_read(s):
        return (s["source_type"] == "yuque" and
                (s["status"] == "failed" or not (s.get("scan") or s.get("method"))))

    owner = user.username
    card = pending_card(jobs.load(db, owner, job_id))
    # Old task cards could contain the same failed link once per task. Keep the
    # original task rows and provenance, then create only one manifest on repair.
    def merge_failed(card):
        seen, rows = {}, []
        for source in card["taskSources"]:
            if source["source_type"] == "yuque" and source["status"] == "failed":
                key = _document_key(source["url"])
                if key in seen:
                    prior = seen[key]
                    parents = prior.setdefault("parents", [prior.get("parent", "")])
                    if source.get("parent") not in parents:
                        parents.append(source["parent"])
                    continue
                seen[key] = source
            rows.append(source)
        card["taskSources"] = rows

    merge_failed(card)
    targets = [(group, i, s["url"], s.get("attachment_id"))
               for group in ("sources", "taskSources")
               for i, s in enumerate(card[group]) if needs_read(s)]
    if not targets:
        return card
    db.rollback()  # Do not hold a row lock while Chrome renders the article.
    results = {}
    for _, _, url, _ in targets:
        if url in results:
            continue
        try:
            results[url] = ext.fetch_yuque(url, owner)
        except ext.SourceError as exc:
            results[url] = str(exc)
        except Exception:
            results[url] = "语雀读取失败，请检查连接后重试"
    job = jobs.load(db, owner, job_id, lock=True)
    card = pending_card(job)
    merge_failed(card)
    for group, index, url, old_id in targets:
        target = card[group][index] if index < len(card[group]) else None
        if (not target or target["url"] != url or target.get("attachment_id") != old_id
                or not needs_read(target)):
            raise HTTPException(409, "需求来源已变化，请重新打开任务")
        result = results[url]
        if isinstance(result, str):
            target["scan_error"] = result
            continue
        if old_id:
            old = db.get(Attachment, old_id)
            if (not old or old.uploaded_by != owner or old.source_url != url or
                    not _retains_text(old.extracted_text, result["text"])):
                target["scan_error"] = "本次读取与原文不一致，已保留原附件并暂停分析"
                continue
        kind = "prd" if group == "sources" else "design"
        att = ext.save_source(db, owner, source_type="yuque", title=result["title"], url=url,
                              kind=kind, text=result["text"]) if result["text"] or not result.get("files") else None
        target["files"] = result.get("files", [])
        target.update(ext.source_brief(att, source_type="yuque", title=result["title"], url=url,
                                      parent=target.get("parent","")))
        target.pop("scan_error", None)
        if result.get("scan"):
            target["scan"] = result["scan"]
        else:
            target["method"] = "external"
        if old_id:
            target["previous_attachment_id"] = old_id
            card["attachment_ids"] = [att.id if i == old_id else i for i in card["attachment_ids"]]
        elif att:
            card["attachment_ids"].append(att.id)
        links = [s["url"] for s in card[group] if s["status"] == "ok"
                 and s["source_type"] in ("yuque", "feishu", "figma")]
        card["meta"]["prd_doc" if kind == "prd" else "design_doc"] = "；".join(dict.fromkeys(links))
    job.state["attachment_ids"] = list(card["attachment_ids"])
    jobs.save(job)
    record(db, user.username, "补全文档", job_id)
    db.commit()
    return card


class ReviewFiles(BaseModel):
    pending: list[str]
    selected: list[str]
    skip_rest: bool = False


def _review_card(db, owner, job_id):
    job = jobs.load(db, owner, job_id, lock=True)
    card = jobs.card_of(job, "zentao_story") or jobs.card_of(job, "document_review")
    if job.status != "tasks" or not card:
        raise HTTPException(409, "当前任务已开始分析或没有附件清单")
    return job, card


def _attach_file(card, item, att):
    item.update(status="ok", attachment_id=att.id, chars=len(att.extracted_text),
                actual_bytes=att.size, message="")
    card["attachment_ids"].append(att.id)


@router.post("/jobs/{job_id}/review-files/{key}/upload")
def upload_review_file(job_id: str, key: str, file: UploadFile,
                       db: Session = Depends(get_db), user: User = Depends(require_qa)):
    job, card = _review_card(db, user.username, job_id)
    row = review_files.pending(card).get(key)
    if not row or row[1]["source_type"] != "yuque":
        raise HTTPException(409, "当前任务没有这份待上传的语雀附件，请重新打开任务")
    group, source, item = row
    try:
        att = review_files.parse_upload(db, user.username, group, source, item, file)
    except ext.SourceError as exc:
        raise HTTPException(422, str(exc)) from exc
    _attach_file(card, item, att)
    item["manual"] = True
    job.state["attachment_ids"] = list(card["attachment_ids"])
    jobs.save(job)
    record(db, user.username, "上传语雀附件", f"{job_id} · {att.id}")
    db.commit()
    return card


@router.post("/jobs/{job_id}/review-files", dependencies=[Depends(yuque_agent.select_reader)])
def review_job_files(job_id: str, body: ReviewFiles, request: Request,
                     db: Session = Depends(get_db), user: User = Depends(require_qa)):
    # Only opaque keys are accepted. Resolve the source, identity, type and size
    # on the server and serialize reviews with analysis and other tabs.
    owner = user.username
    job, card = _review_card(db, owner, job_id)
    pending = review_files.pending(card)
    selected = set(body.selected)
    if (not pending or set(body.pending) != pending.keys() or not selected.issubset(pending)
            or len(body.selected) != len(selected)):
        raise HTTPException(409, "附件清单已变化，请重新打开任务")
    if not selected and not body.skip_rest:
        raise HTTPException(422, "请勾选需要下载的附件或明确跳过")
    for key in selected:
        _, source, item = pending[key]
        if source["source_type"] == "yuque" and not review_files.YUQUE_AUTO_DOWNLOAD:
            raise HTTPException(422, review_files.MANUAL_HINT)
        error = review_files.blocked(item)
        if error:
            raise HTTPException(422, error)
        if source["source_type"] != "yuque":
            _check_base(card["base_url"])
    for key, (group, source, item) in pending.items():
        if key not in selected:
            if body.skip_rest:
                item.update(status="skipped", message="")
            continue
        try:
            att = review_files.parse_download(db, owner, card, group, source, item)
        except (ext.SourceError, ZentaoError) as exc:
            item.update(status="failed", message=str(exc)[:180])
            continue
        except OSError:
            item.update(status="failed", message="未能读取下载文件，请检查本机下载目录权限或手动上传")
            continue
        _attach_file(card, item, att)
    job.state["attachment_ids"] = list(card["attachment_ids"])
    jobs.save(job)
    record(db, user.username, "处理任务附件", f"{job_id} · 选择 {len(body.selected)} 个")
    db.commit()
    return card
