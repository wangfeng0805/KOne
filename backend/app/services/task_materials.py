"""Server-owned input manifest and bounded excerpts for the current task only."""

from dataclasses import dataclass
from itertools import islice
import re

from fastapi import HTTPException

from ..domain.cards import card_of
from ..domain.text_rules import image_addresses, mask_image_addresses, mask_known_addresses
from ..models import Attachment
from . import decision_scope, source_windows
from .matrix_recovery import digest, STALE

# The final bound is checked against the complete routed request, including tool schemas.
DIRECTORY_LIMIT = 14000
PAGE = 20


@dataclass(frozen=True)
class Document:
    id: int
    title: str
    text: str
    info: dict


def read(db, files):
    from .source_reading import read_attachment

    docs = []
    for row in files:
        parsed = read_attachment(db, row)
        docs.append(Document(row.id, row.filename, parsed.text, parsed.info))
    return docs


def describe(docs):
    items = [dict(doc.info, id=doc.id, title=doc.title) for doc in docs]
    gaps = [it for it in items if it["status"] in ("missing", "partial")]
    ordered = (
        gaps
        + [it for it in items if it["status"] == "recovered"]
        + [it for it in items if it["status"] == "complete"]
    )
    # Keep excerpts out of job history. Always lead with the actionable gaps.
    return dict(
        total=len(items),
        recovered=sum(it["status"] == "recovered" for it in items),
        blocked=len(gaps),
        items=ordered,
    )


def revision(docs):
    return digest(
        [(doc.id, doc.title, doc.info["version"], doc.info["status"], doc.info["missing"]) for doc in docs]
    )


def files_for(db, owner, ids):
    rows = db.query(Attachment).filter(Attachment.id.in_(ids), Attachment.uploaded_by == owner)
    indexed = {r.id: r for r in rows.populate_existing()} if ids else {}
    if len(indexed) != len(set(ids)):
        raise HTTPException(403, "本轮附件已失效或无权使用")
    return [indexed[i] for i in dict.fromkeys(ids)]


def check(db, job, *, allow_incomplete=False):
    """An earlier confirmation cannot silently become permission to read a replacement."""
    if not job.state.get("input_version"):
        return
    current = read(db, files_for(db, job.owner, job.state["attachment_ids"]))
    if revision(current) != job.state["input_version"]:
        raise HTTPException(409, STALE)
    if not allow_incomplete and any(d.info["status"] in ("partial", "missing") for d in current):
        raise HTTPException(409, "资料未读全，请按资料清单补齐缺失范围后重新读取，暂不能自动出稿")


def authorize(db, job):
    from . import delegation, matrix

    delegation.check_access(db, job)
    # matrix.check_source also verifies the input manifest, even before a matrix exists.
    card = card_of(job, "coverage") or {}
    matrix.check_source(db, job, card)


def feedback(db, owner, job_id, expected_revision):
    from . import matrix_batches

    job = matrix_batches.lock_job(db, owner, job_id)
    card = card_of(job, "coverage")
    if card and card.get("_source_version"):
        if expected_revision != card["revision"]:
            raise HTTPException(409, "测试范围已更新，请重新打开任务后评价")
        authorize(db, job)
    elif expected_revision is not None:
        raise HTTPException(409, "当前任务没有对应的矩阵修订")
    elif job.state.get("input_version"):
        check(db, job, allow_incomplete=True)
    return job


def _position(body, question):
    match = re.search(r"第\s*([1-9]\d{0,6})\s*([页行字])", question[:1000])
    if not match:
        return None
    n, unit = int(match[1]), match[2]
    if unit == "页":
        index = body.find(f"--- 第 {n} 页 ---")
        return index if index >= 0 else None
    if unit == "行":
        if n == 1:
            return 0
        line = next(islice(re.finditer(r"\n", body), n - 2, n - 1), None)
        return line.end() if line else None
    return n - 1 if n <= len(body) else None


def _excerpt(body, size, question):
    """Include the head and tail, plus a located passage for the question/acceptance heading."""
    if len(body) <= size:
        return body
    if size < 70:
        return "…" + body[-max(1, size - 1) :]
    width = (size - 58) // 3
    terms = re.findall(r"[A-Za-z0-9_@.]{3,}|[\u4e00-\u9fff]{2,}", question[:1000])
    terms = sorted(set(terms), key=lambda s: (-len(s), s))
    # Look for an exact term first, then a short phrase inside a Chinese question.
    keys = terms[:12] + [t[i : i + 3] for t in terms[:4] for i in range(min(len(t) - 2, 16))]
    middle = next(
        (
            n
            for term in [*keys, "验收标准", "仅管理员", "例外", "不得"]
            if width <= (n := body.find(term, width)) < len(body) - width
        ),
        len(body) // 2,
    )
    if (anchor := _position(body, question)) is not None:
        middle = anchor
    start = max(width, min(middle - width // 3, len(body) - 2 * width))
    return (
        f"{body[:width]}\n…〔字符 {start + 1} 起〕{body[start : start + width]}\n"
        f"…〔字符 {len(body) - width + 1} 起〕{body[-width:]}"
    )


def directory(docs, *, limit=DIRECTORY_LIMIT, question="", confirmed=None, mask=True):
    if not docs or limit < 100:
        return ""
    ignored = decision_scope.terms(confirmed or {})
    addresses = image_addresses({d.id: (d.title, d.text) for d in docs}) if mask else set()
    count = min(len(docs), max(1, (limit - 90) // 170))
    # A named file on a later page must still be reachable without growing the directory.
    named = [d for d in docs if len(d.title) >= 3 and d.title in question[:1000]]
    if named and (count < len(docs) or re.search(r"第\s*\d+\s*[页行字]", question)):
        matches = {d.id for d in named}
        docs = named + [d for d in docs if d.id not in matches]
        count = min(count, max(1, (limit - 90) // 500))
    each = (limit - 90) // count
    sections = []
    for i, doc in enumerate(docs[:count], 1):
        body = doc.text
        if ignored:
            # Keep offsets valid when a confirmed exclusion precedes the requested passage.
            body = re.sub(
                r"[^。；！\n]+",
                lambda m: " " * len(m[0]) if decision_scope.excluded(m[0], ignored) else m[0],
                body,
            )
        if mask:
            body = source_windows.mask_ocr(body, doc.title, addresses=addresses)
        title = (mask_known_addresses(mask_image_addresses(doc.title), addresses) if mask else doc.title)[:64]
        label = {"recovered": "已补取", "partial": "有缺页", "missing": "无正文"}.get(
            doc.info["status"], "已读取"
        )
        header = f"### {i} {title} · {label} {len(body)} 字"
        room = each - len(header) - 12
        if len(body) > room:
            header += " · 节选"
        sections.append(header + "\n" + _excerpt(body, room, question))
    suffix = f"\n另有 {len(docs) - count} 份待分段核对。" if count < len(docs) else ""
    return "## 任务资料目录及原文。节选不代表全文，不对未显示范围推断。\n" + "\n\n".join(sections) + suffix


def bind(db, job, *, allow_incomplete=False):
    """Keep task checks live across internal model retries and route changes."""
    from ..ai_platform import gateway

    def verify():
        with db.no_autoflush:
            if worker := db.info.get("worker_turn"):
                worker.check(db)
            if allow_incomplete and not card_of(job, "coverage"):
                from . import delegation

                delegation.check_access(db, job)
                check(db, job, allow_incomplete=True)
            else:
                authorize(db, job)

    return gateway.before_send(verify)
