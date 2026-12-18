"""禅道需求 → 关联文档（语雀/飞书/Figma/附件）→ 关联研发任务（需测试人员确认）→ 交给 Agent 生成用例。"""
import mimetypes
from pathlib import Path
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import Attachment, User
from ..services import doc_parser, jobs, yuque_browser
from ..services import external_docs as ext
from ..services.auth import current_user
from ..services.zentao import ZentaoClient, ZentaoError, parse_story_url

router = APIRouter(prefix="/api", tags=["zentao"])
_IMG_EXTS = {"png", "jpg", "jpeg", "gif", "webp", "bmp"}
_MAX_FILES = 8


class StoryReq(BaseModel):
    url: str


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


def _link_sources(db: Session, user: str, links: list[str], zentao_host: str, kind: str, parent: str) -> list[dict]:
    out = []
    for url in links[:12]:
        host = urlparse(url).netloc
        if host == zentao_host:
            continue
        typ = ext.classify_link(url)
        if typ == "other":
            out.append(ext.source_brief(None, source_type="other", title=url, url=url, status="skipped",
                                        message="暂不支持自动读取此类链接，如需参考请下载后上传", parent=parent))
            continue
        out.extend(ext.fetch_link(db, user, url, kind, parent=parent))
    return out


def _file_sources(db: Session, user: str, zc: ZentaoClient, files: list[dict], kind: str, parent: str) -> list[dict]:
    out = []
    for f in files[:_MAX_FILES]:
        title = f.get("title") or f"附件{f['id']}"
        extn = (f.get("extension") or Path(title).suffix.lstrip(".")).lower()
        name = title if title.lower().endswith(f".{extn}") or not extn else f"{title}.{extn}"
        url = f"{zc.base}file-download-{f['id']}-click.html"
        data = zc.download_file(f["id"])
        if not data:
            out.append(ext.source_brief(None, source_type="zentao_file", title=name, url=url, status="failed",
                                        message="附件下载失败", parent=parent))
            continue
        is_img = extn in _IMG_EXTS
        att = ext.save_source(db, user, source_type="zentao_file", title=name, url=url,
                              kind="image" if is_img else kind, text="", data=data, filename=name,
                              mime=mimetypes.guess_type(name)[0] or "")
        caption, text = doc_parser.parse_file(att.stored_path, name, att.mime)
        att.caption, att.extracted_text = caption or att.caption, text or caption or ""
        if not att.extracted_text.strip():
            out.append(ext.source_brief(att, source_type="zentao_file", title=name, url=url, status="failed",
                                        message="附件格式暂不支持解析", parent=parent))
            continue
        out.append(ext.source_brief(att, source_type="zentao_file", title=name, url=url, parent=parent))
    return out


@router.get("/integrations/status")
def integrations(user: User = Depends(current_user)):
    return {**ext.integration_status(), "zentao_base_url": settings.ZENTAO_BASE_URL,
            "yuque_profile": yuque_browser.enabled(user.username)}


@router.post("/integrations/yuque/login")
def login_yuque(request: Request, user: User = Depends(current_user)):
    if not request.client or request.client.host not in ("127.0.0.1", "::1"):
        raise HTTPException(403, "请在运行 KasiQA 的 Mac 本机登录语雀")
    try:
        yuque_browser.login(user.username)
    except ext.SourceError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"opened": True}


@router.post("/documents/read")
def read_document(body: StoryReq, db: Session = Depends(get_db), user: User = Depends(current_user)):
    url = body.url.strip()
    parsed = urlparse(url)
    typ = ext.classify_link(url)
    if (typ not in ("yuque", "feishu") or parsed.scheme != "https" or parsed.username
            or (typ == "yuque" and len(parsed.path.strip("/").split("/")) != 3)):
        raise HTTPException(400, "请使用飞书或语雀 HTTPS 文档详情链接")
    source = ext.fetch_link(db, user.username, url, "prd")[0]
    if source["status"] != "ok":
        raise HTTPException(422, source["message"])
    att = db.get(Attachment, source["attachment_id"])
    db.commit()
    return {"id": att.id, "kind": att.kind, "filename": att.filename, "source_type": typ,
            "caption": att.caption, "text_length": len(att.extracted_text),
            "preview": att.extracted_text[:240], "url": url}


@router.post("/zentao/story")
def read_story(body: StoryReq, db: Session = Depends(get_db), user: User = Depends(current_user)):
    try:
        info = parse_story_url(body.url)
    except ZentaoError as e:
        raise HTTPException(400, str(e)) from e
    _check_base(info["base_url"])
    who = user.username
    try:
        with ZentaoClient(info["base_url"]) as zc:
            s = zc.get_story(info["story_id"], info["execution_id"])
            spec, verify = ext.html_to_text(s["spec"]), ext.html_to_text(s["verify"])
            head = [f"禅道需求 #{s['id']}：{s['title']}"]
            for label, key in (("所属产品", "product"), ("所属模块", "module"), ("需求状态", "status"),
                               ("所处阶段", "stage"), ("优先级", "pri"), ("类别", "category"), ("关键词", "keywords")):
                if s.get(key) not in (None, "", "/"):
                    head.append(f"{label}：{s[key]}")
            text = "\n".join(head) + f"\n\n## 需求描述\n{spec or '（空）'}\n\n## 验收标准\n{verify or '（空）'}"
            ocr = zc.ocr_inline_images(s["spec"] + s["verify"])
            if ocr:
                text += "\n\n" + ocr
            story_url = info["url"] or s["url"]
            story_att = ext.save_source(db, who, source_type="zentao_story", kind="prd",
                                        title=f"禅道需求 #{s['id']} {s['title']}", url=story_url, text=text)
            sources = [ext.source_brief(story_att, source_type="zentao_story", title=story_att.filename, url=story_url)]
            parent = f"需求 #{s['id']}"
            host = urlparse(zc.base).netloc
            sources += _link_sources(db, who, ext.extract_links(s["spec"], s["verify"]), host, "prd", parent)
            sources += _file_sources(db, who, zc, s["files"], "prd", parent)
    except ZentaoError as e:
        raise HTTPException(400, str(e)) from e
    db.flush()
    ok_ids = [x["attachment_id"] for x in sources if x["status"] == "ok" and x["attachment_id"]]
    prd_links = [x["url"] for x in sources if x["status"] == "ok" and x["source_type"] in ("yuque", "feishu")]
    result = {
        "base_url": info["base_url"],
        "story": {k: s[k] for k in ("id", "title", "product", "module", "status", "stage", "pri", "url")} | {"url": story_url},
        "tasks": s["tasks"], "sources": sources, "attachment_ids": ok_ids,
        "meta": {"requirement_ids": f"#{s['id']}", "prd_doc": "；".join(prd_links[:3]) or story_url},
        "integrations": ext.integration_status(),
    }
    job = jobs.story_job(db, who, result)
    db.commit()
    return dict(result, job_id=job.id)


@router.post("/zentao/tasks")
def read_tasks(body: TasksReq, db: Session = Depends(get_db), user: User = Depends(current_user)):
    _check_base(body.base_url)
    job = jobs.load(db, user.username, body.job_id, lock=True) if body.job_id else None
    if job:
        card = jobs.card_of(job, "zentao_story")
        if (job.status != "tasks" or not card or card["_phase"] != "confirm"
                or card["base_url"] != body.base_url or card["story"]["id"] != body.story_id
                or not set(body.task_ids).issubset(t["id"] for t in card["tasks"])):
            raise HTTPException(409, "请重新打开需求并确认其关联任务")
    if len(body.task_ids) > 20:
        raise HTTPException(422, "每次最多读取 20 个任务")
    if not body.task_ids:
        raise HTTPException(400, "请至少勾选一个关联任务")
    who = user.username
    sources: list[dict] = []
    tasks_out: list[dict] = []
    try:
        with ZentaoClient(body.base_url) as zc:
            for tid in body.task_ids[:20]:
                try:
                    t = zc.get_task(tid)
                except ZentaoError as e:
                    sources.append(ext.source_brief(None, source_type="zentao_task", title=f"任务 #{tid}",
                                                    url=zc.page_url("task", tid), status="failed", message=str(e)))
                    continue
                brief = zc._task_brief(t)
                desc_html = t.get("desc") or ""
                desc = ext.html_to_text(desc_html)
                text = (f"禅道研发任务 #{tid}：{brief['name']}\n关联需求：#{body.story_id}\n"
                        f"任务类型：{brief['type']}\n状态：{brief['status']}\n指派给：{brief['assignedTo']}\n\n"
                        f"## 任务描述\n{desc or '（空）'}")
                ocr = zc.ocr_inline_images(desc_html)
                if ocr:
                    text += "\n\n" + ocr
                att = ext.save_source(db, who, source_type="zentao_task", kind="design",
                                      title=f"禅道任务 #{tid} {brief['name']}", url=brief["url"], text=text)
                sources.append(ext.source_brief(att, source_type="zentao_task", title=att.filename, url=brief["url"]))
                parent = f"任务 #{tid}"
                links = ext.extract_links(desc_html)
                sources += _link_sources(db, who, links, urlparse(zc.base).netloc, "design", parent)
                sources += _file_sources(db, who, zc, t.get("files") or [], "design", parent)
                tasks_out.append(brief)
    except ZentaoError as e:
        raise HTTPException(400, str(e)) from e
    db.flush()
    ok_ids = [x["attachment_id"] for x in sources if x["status"] == "ok" and x["attachment_id"]]
    design_links = [x["url"] for x in sources if x["status"] == "ok" and x["source_type"] in ("yuque", "feishu", "figma")]
    result = {"tasks": tasks_out, "sources": sources, "attachment_ids": ok_ids,
            "meta": {"design_doc": "；".join(dict.fromkeys(design_links)) if design_links else
                     "；".join(t["url"] for t in tasks_out[:3])}}

    if job:
        card.update(taskSources=sources, _taskChecked=body.task_ids, _phase="done")
        card["meta"].update(result["meta"])
        card["attachment_ids"] = list(dict.fromkeys(card["attachment_ids"] + ok_ids))
        job.state["attachment_ids"] = card["attachment_ids"]
        jobs.save(job)
    db.commit()
    return result
