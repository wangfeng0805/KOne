"""Bounded ZenTao reads. Workers never touch a Session. Only the coordinator saves results."""
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import closing
from contextvars import copy_context
from copy import deepcopy
from dataclasses import dataclass
import logging
from queue import SimpleQueue
from threading import BoundedSemaphore, Event, Lock
from time import monotonic
from uuid import uuid4

from fastapi import HTTPException

from ..ai_platform import interrupts, tracing
from ..db import SessionLocal
from ..models import GenerationJob
from . import credential_guard, external_docs as ext, job_process, jobs, review_files, turn_guard, zentao_links
from .audit import record
from .zentao import ZentaoClient, ZentaoError, redact_snapshot

log = logging.getLogger(__name__)
TASK_SECONDS = 60
IMAGE_SECONDS = 20
BATCH_SECONDS = 180
CONCURRENCY = 3
_MAX_BATCHES = 3
_slots = BoundedSemaphore(_MAX_BATCHES)
_batches = ThreadPoolExecutor(_MAX_BATCHES, thread_name_prefix="zentao-batch")
_network = ThreadPoolExecutor(_MAX_BATCHES * CONCURRENCY, thread_name_prefix="zentao-read")
_signals = {}
_lock = Lock()
_STOPPED = {"cancelled": "已取消读取", "timeout": "整批读取超时", "interrupted": "读取中断"}


@dataclass
class Update:
    tid: int | None
    status: str
    detail: str
    elapsed_ms: int = 0
    document: tuple | None = None


def _loading(notices, tid, stop, deadline):
    def pause(delay):
        notices.put(Update(tid, "running", f"禅道站点正在加载，{delay} 秒后重试"))
        if stop.wait(min(delay, max(0, deadline - monotonic()))) or monotonic() >= deadline:
            raise TimeoutError
    return pause


def _read(client, tid, story_id, links, stop, deadline, notices, permits):
    # A timed-out HTTP call may still be unwinding. Count it against this batch
    # until the thread actually exits, even if its result has been discarded.
    while not permits.acquire(timeout=.1):
        if stop.is_set() or monotonic() >= deadline:
            raise TimeoutError
    try:
        return _document(client, tid, story_id, links, stop, deadline, notices)
    finally:
        permits.release()


def _document(client, tid, story_id, links, stop, deadline, notices):
    def check():
        interrupts.checkpoint()
        if stop.is_set() or monotonic() >= deadline:
            raise TimeoutError

    check()
    with closing(client.fork_reader()) as reader:
        reader.on_loading = _loading(notices, tid, stop, deadline)
        task = reader.get_task(tid)
        check()
        parent = task.get("story")
        if isinstance(parent, dict):
            parent = parent.get("id")
        if str(task.get("id")) != str(tid) or (parent not in (None, "") and str(parent) != str(story_id)):
            raise ZentaoError("研发任务与本次需求不匹配，未纳入分析，请核对关联关系")
        brief = reader._task_brief(task)
        html = task.get("desc") or ""
        desc = ext.html_to_text(html)
        text = (f"禅道研发任务 #{tid}：{brief['name']}\n关联需求：#{story_id}\n"
                f"任务类型：{brief['type']}\n状态：{brief['status']}\n\n"
                f"## 任务描述\n{desc or '（空）'}")
        files = task.get("files") or []
        # Optional image downloads (including alternate URLs) share one budget.
        # Retain the task text even if the hosted site's file service is slow.
        image_end = min(monotonic() + IMAGE_SECONDS, deadline - min(3, TASK_SECONDS / 4))
        reader.image_budget = lambda: 0 if stop.is_set() else image_end - monotonic()
        if "<img" in html.lower():
            notices.put(Update(tid, "running", "已读取任务正文，正在读取正文图片"))
        ocr = reader.ocr_inline_images(html, attachments=files)
        text, brief, urls = redact_snapshot(text, ocr, dict(brief, files=files), ext.extract_links(html))
    check()
    prepared = list(links.prepare(urls, f"任务 #{tid}", check))
    check()
    return text, brief, prepared, reader.missing_images


def _error(exc):
    if isinstance(exc, ZentaoError):
        return str(exc)
    if isinstance(exc, TimeoutError):
        return "单项读取超时，请重试"
    log.warning("ZenTao task failed: %s", type(exc).__name__)
    return "任务读取失败，请单独重试"


def _events(body, who, card, stop, started):
    """Bound login and reads by wall time, including OCR and document fetches."""
    links = zentao_links.TaskLinks(who, body.base_url, card["taskSources"])
    pending = deque(dict.fromkeys(body.task_ids))
    deadline = started + BATCH_SECONDS
    active = {}
    permits = BoundedSemaphore(CONCURRENCY)
    if stop.is_set():
        return
    try:
        client = ZentaoClient(body.base_url)
    except ZentaoError as exc:
        for tid in pending:
            yield Update(tid, "error", _error(exc))
        return
    notices = SimpleQueue()
    client.on_loading = _loading(notices, None, stop, deadline)
    login = _network.submit(client.login)
    try:
        while not login.done():
            interrupts.checkpoint()
            if stop.is_set() or monotonic() >= deadline:
                return
            wait([login], timeout=.1)
            while not notices.empty():
                yield notices.get()
        try:
            login.result()
        except Exception as exc:
            for tid in pending:
                yield Update(tid, "error", _error(exc))
            return
        while pending or active:
            interrupts.checkpoint()
            if stop.is_set() or monotonic() >= deadline:
                return
            while pending and len(active) < CONCURRENCY:
                if stop.is_set() or monotonic() >= deadline:
                    return
                tid = pending.popleft()
                begin = monotonic()
                end = min(begin + TASK_SECONDS, deadline)
                future = _network.submit(copy_context().run, _read, client, tid, body.story_id,
                                         links, stop, end, notices, permits)
                active[future] = (tid, begin, end)
                yield Update(tid, "running", "正在读取任务描述和关联资料")
            wait(active, timeout=.1, return_when=FIRST_COMPLETED)
            while not notices.empty():
                notice = notices.get()
                if any(tid == notice.tid for tid, _, _ in active.values()):
                    yield notice
            for future, (tid, begin, end) in list(active.items()):
                now = monotonic()
                if stop.is_set() or now >= deadline:
                    return
                if not future.done() and now < end:
                    continue
                del active[future]
                elapsed = int((now - begin) * 1000)
                try:
                    if not future.done():
                        future.cancel()
                        raise TimeoutError
                    document = future.result()
                except Exception as exc:
                    yield Update(tid, "error", _error(exc), elapsed)
                else:
                    yield Update(tid, "ok", "任务资料已保存", elapsed, document)
    finally:
        stop.set()
        for future in active:
            future.cancel()
        login.cancel()
        login.add_done_callback(lambda _: client.close())


def _progress(read):
    items = read["items"]
    done = sum(i["status"] in ("ok", "error") for i in items)
    read.update(total=len(items), completed=done)
    read.pop("detail", None)
    status = read["status"]
    label = {"running": "正在读取关联任务", "done": "关联任务读取完成",
             "partial": "部分任务需核对", **_STOPPED}[status]
    progress = f"已处理 {done}/{len(items)} 项，成功 {sum(i['status']=='ok' for i in items)} 项"
    read["process"] = [dict(id=read["run_id"], kind="step", label=label, detail=progress,
                            status={"running": "running", "done": "ok"}.get(status, "warning"))]
    for item in items:
        if item["status"] != "pending":
            read["process"].append(dict(id=f"{read['run_id']}-{item['id']}", kind="step",
                                        label=f"读取研发任务 #{item['id']}", detail=item["detail"],
                                        status="warning" if item.get("missing_images") else item["status"],
                                        elapsed_ms=item.get("elapsed_ms")))


def _begin(body, card):
    ids = list(dict.fromkeys(body.task_ids))
    items = []
    if body.retry:
        read = card.get("task_read", {})
        allowed = {i["id"] for i in read.get("items", []) if i["status"] in ("error", "stopped")}
        if not body.run_id or read.get("run_id") != body.run_id or not set(ids) <= allowed:
            raise HTTPException(409, "只能重试本次失败或停止的关联任务，请刷新后重试")
        items = read["items"]
        card["taskSources"] = [s for s in card["taskSources"] if s.get("task_id") not in ids]
    else:
        card["_taskChecked"] = ids
        items = [{"id": tid} for tid in ids]
    for item in items:
        if item["id"] in ids:
            item.pop("elapsed_ms", None)
            item.update(status="pending", detail="等待读取")
    read = dict(run_id=uuid4().hex, status="running", items=items)
    card.update(task_read=read, _phase="reading")
    _progress(read)
    read["detail"] = "正在连接禅道并验证登录状态"
    return read


def _persist(db, who, card, update):
    tid = update.tid
    text, brief, planned, missing = update.document
    rows = deepcopy(card["taskSources"])
    seen = {f["file_id"] for s in card["sources"] + rows for f in s.get("files", []) if "file_id" in f}
    files = review_files.zentao_files(brief.pop("files"), seen)
    att = ext.save_source(db, who, source_type="zentao_task", kind="attachment",
                          title=f"禅道任务 #{tid} {brief['name']}", url=brief["url"], text=text)
    source = ext.source_brief(att, source_type="zentao_task", title=att.filename, url=brief["url"])
    source.update(files=files, task_id=tid)
    if missing:
        update.detail = "任务正文已保存，部分正文图片未读全，请核对原文"
        source.update(missing_images=missing, message=update.detail)
    linked = zentao_links.save_prepared(db, who, planned, f"任务 #{tid}", rows)
    return rows + [source] + [dict(s, task_id=tid) for s in linked]


def _apply(db, who, card, update):
    tid = update.tid
    if tid is None:
        card["task_read"]["detail"] = update.detail
        card["task_read"]["process"][0]["detail"] = update.detail
        return
    if update.status == "ok":
        try:
            with db.begin_nested():
                rows = _persist(db, who, card, update)
                credential_guard.check_source(rows)
        except Exception as exc:
            log.warning("ZenTao task save failed: %s", type(exc).__name__)
            update.status, update.detail = "error", "资料保存失败，请单独重试"
        else:
            card["taskSources"] = rows
    if update.status == "error":
        url = f"{card['base_url'].rstrip('/')}/task-view-{tid}.html"
        source = ext.source_brief(None, source_type="zentao_task", title=f"任务 #{tid}",
                                  url=url, status="failed", message=update.detail)
        card["taskSources"].append(dict(source, task_id=tid))
    if update.status != "running":
        order = {key: n for n, key in enumerate(card["_taskChecked"])}
        card["taskSources"].sort(key=lambda s: order.get(s.get("task_id"), len(order)))
        ids = [s["attachment_id"] for s in card["taskSources"] if s.get("attachment_id")]
        card["attachment_ids"] = list(dict.fromkeys(card["attachment_ids"] + ids))
        links = [s["url"] for s in card["taskSources"] if s["status"] == "ok"
                 and s["source_type"] in ("yuque", "feishu", "figma")]
        card["meta"]["design_doc"] = "；".join(dict.fromkeys(links))
    read = card["task_read"]
    item = next(i for i in read["items"] if i["id"] == tid)
    if update.status == "ok" and update.document[3]:
        item["missing_images"] = update.document[3]
    item.update(status=update.status, detail=update.detail, elapsed_ms=update.elapsed_ms)
    _progress(read)
    if update.status == "running" and "站点正在加载" in update.detail:
        read["detail"] = update.detail


def _finish(card, reason=None):
    read = card["task_read"]
    for item in read["items"]:
        if item["status"] in ("running", "pending"):
            reason = reason or "timeout"
            item.update(status="stopped", detail=_STOPPED[reason] + "，可单独重试")
    read["status"] = reason or ("done" if all(i["status"] == "ok" for i in read["items"]) else "partial")
    card["_phase"] = "done"
    _progress(read)


def synchronous(body, db, who, job):
    """Keep the existing API shape and the dispatcher's atomic intake transaction."""
    card = jobs.card_of(job, "zentao_story") if job else dict(base_url=body.base_url, sources=[],
                                                           taskSources=[], attachment_ids=[], meta={})
    read = _begin(body, card)
    briefs = {}
    with closing(_events(body, who, card, Event(), monotonic())) as events:
        for update in events:
            _apply(db, who, card, update)
            if update.status == "ok":
                briefs[update.tid] = update.document[1]
            if update.tid is None:
                job_process.mark("正在连接禅道", update.detail)
            else:
                status = "warning" if update.status == "ok" and update.document[3] else update.status
                job_process.task_step(read["run_id"], update.tid, status, update.detail, update.elapsed_ms)
    _finish(card)
    for item in read["items"]:
        if item["status"] == "stopped":
            job_process.task_step(read["run_id"], item["id"], "stopped", item["detail"], 0)
    if job:
        job.state["attachment_ids"] = card["attachment_ids"]
        jobs.save(job)
    record(db, who, "关联研发任务", str(body.task_ids))
    rows = card["taskSources"]
    return dict(tasks=[briefs[k] for k in card["_taskChecked"] if k in briefs], sources=rows,
                attachment_ids=[s["attachment_id"] for s in rows if s.get("attachment_id")],
                meta={"design_doc": card["meta"].get("design_doc", "")}, task_read=card["task_read"])


def response(card):
    if not card or not card.get("task_read"):
        raise HTTPException(404, "尚未读取关联任务")
    result = dict(task_read=card["task_read"])
    if card["task_read"]["status"] != "running":
        result["review"] = card
    return result


def _complete(db, job, card, reason=None, started=None):
    _finish(card, reason)
    job.state.pop("task_read_run", None)
    jobs.save(job)
    tracing.read_snapshot(db, job, card, started)
    if reason:
        tracing.snapshot(db, job, _STOPPED[reason], card["task_read"]["items"], status="warning")


def cancel(db, job, run_id):
    card = jobs.card_of(job, "zentao_story")
    if job.status != "tasks" or job.state.get("task_read_run") != run_id:
        raise HTTPException(409, "本次读取已经结束，请刷新进度")
    _complete(db, job, card, "cancelled")
    record(db, job.owner, "取消读取关联研发任务", job.id)
    db.commit()
    with _lock:
        if stop := _signals.get(run_id):
            stop.set()
    return response(card)


def recover(db):
    """Single-server startup. Never restart external reads without renewed user consent."""
    for job in db.query(GenerationJob).filter(GenerationJob.status == "tasks",
                                           GenerationJob.state["task_read_run"].as_string().is_not(None)):
        _complete(db, job, jobs.card_of(job, "zentao_story"), "interrupted")


def _checkpoint(body, who, run_id, started, update=None, reason=None):
    with SessionLocal() as db:
        turn_guard.lock_writes(db)
        job = jobs.load(db, who, body.job_id, lock=True, task_read=True)
        if job.status != "tasks" or job.state.get("task_read_run") != run_id:
            return False
        card = jobs.card_of(job, "zentao_story")
        if update is None:
            _complete(db, job, card, reason, started)
        else:
            _apply(db, who, card, update)
            job.state["attachment_ids"] = card["attachment_ids"]
            jobs.save(job)
        db.commit()
        return True


def _worker(body, who, card, run_id, stop):
    started = monotonic()
    try:
        with closing(_events(body, who, card, stop, started)) as events:
            for update in events:
                if not _checkpoint(body, who, run_id, started, update):
                    return
        _checkpoint(body, who, run_id, started)
    except Exception as exc:
        log.warning("ZenTao batch %s interrupted: %s", run_id, type(exc).__name__)
        _checkpoint(body, who, run_id, started, reason="interrupted")
    finally:
        with _lock:
            _signals.pop(run_id, None)
        _slots.release()


def start(db, job, card, body):
    read = _begin(body, card)
    if not _slots.acquire(blocking=False):
        raise HTTPException(429, "关联任务读取繁忙，请稍后重试")
    run_id = read["run_id"]
    stop = Event()
    with _lock:
        _signals[run_id] = stop
    try:
        job.state["task_read_run"] = run_id
        jobs.save(job)
        record(db, job.owner, "重试关联研发任务" if body.retry else "关联研发任务", str(body.task_ids))
        db.commit()
        _batches.submit(copy_context().run, _worker, body, job.owner, card, run_id, stop)
    except Exception:
        with _lock:
            _signals.pop(run_id, None)
        _slots.release()
        db.rollback()
        _checkpoint(body, job.owner, run_id, monotonic(), reason="interrupted")
        raise
    return response(card)
