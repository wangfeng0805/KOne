"""Question-scoped, permission-checked evidence for assigned work."""
import re
from collections import defaultdict

from ..domain.text_rules import OCR_MARK
from ..models import Attachment
from . import enterprise, matrix

_CODE = {"代码片段", "代码", "code", "source_code"}
_TECH = re.compile(r"端口|配置|协议|认证方式|参数名|字段名|默认值|接口路径|超时|编码|加密|port|smtp|oauth|tls", re.I)
_FIELD = re.compile(
    r"\|?\s*(Port|端口|Encryption Method|加密方式|Permission|权限码|认证方式|Authentication Method|协议)"
    r"\s*[:：|]\s*([a-zA-Z0-9_.+-]{2,40})\s*\|?", re.I)
_QUERY = re.compile(r"(?:请问)?(.+?)(?:为多少|是多少|是什么|是哪个|用什么|为|是)?[?？]?")


def _headers(line, name):
    """A numbered prompt can introduce a separate answer line in OCR."""
    return bool(re.match(r"^\d+[.)、] ", line) and not re.search(r"\d", line.split(maxsplit=1)[-1])
                and name in line.lower() and not re.search(r"[:：=]|不|禁|仅|instead|except", line, re.I))


def _fields(docs):
    """Only short, non-secret, single-line settings. Never infer a hostname from OCR."""
    matched = defaultdict(list)
    for key, d in docs.items():
        for n, line in enumerate(d["text"].splitlines(), 1):
            hit = _FIELD.fullmatch(line.strip())
            if hit:
                matched[hit[1].lower()].append((hit[1], hit[2], key, n))
    return {name: rows[0] for name, rows in matched.items()
            if len({r[1] for r in rows}) == 1
            and not any(name in line.lower() and not _FIELD.fullmatch(line.strip())
                        for doc in docs.values() for line in doc["text"].splitlines()
                        if not _headers(line, name))}


def inspect(db, job, card, questions, docs):
    scope = matrix.context(dict(project=job.state.get("project", ""), confirmed=card))
    auth = (db, job.owner, job.state["library_id"])
    enabled = matrix.source_allowed(job, "knowledge")
    links = {}
    if enabled:
        for q in questions[:6]:
            hits = enterprise.retrieve(*auth, q["question"], **scope, limit=3, for_model=True)
            links[q["id"]] = {h["id"] for h in hits}
    ids = sorted({i for values in links.values() for i in values})

    def current():
        if not ids or not matrix.source_allowed(job, "knowledge"):
            return {}
        return {h["id"]: h for h in enterprise.resolve(*auth, ids, **scope) if h["id"] in ids}
    passages = current()
    code = {i for i, h in passages.items() if (h.get("knowledge_type") or "").lower() in _CODE}
    tasks = db.query(Attachment).filter(Attachment.id.in_(job.state["attachment_ids"]),
        Attachment.uploaded_by == job.owner, Attachment.source_type == "zentao_task").count()
    card["verification"] = dict(
        tasks=tasks, images=sum(len(OCR_MARK.findall(d["text"])) for d in docs.values()),
        knowledge=enabled, rules=len(passages)-len(code), code=len(code),
    )
    card["verified_facts"] = [dict(subject=name, answer=value, basis=f"{docs[key]['title']} · 第 {line} 行")
                              for name, value, key, line in _fields(docs).values()]
    external = {"rule:"+i: dict(id="rule:"+i, title="代码片段" if i in code else "公司知识库规则", text=h["text"])
                for i, h in passages.items()}

    def validate():
        latest = current()
        changed = {i for i in ids if i not in latest or latest[i] != passages.get(i)}
        def sources(q):
            candidates = links.get(q["id"], set())
            if candidates & changed:
                return {}
            return {**docs, **{"rule:"+i: external["rule:"+i] for i in candidates}}
        return sources
    return {**docs, **external}, validate


def permitted(q, proposal, docs):
    key = proposal.get("source")
    if not isinstance(key, str) or key not in docs:
        return False
    return docs[key]["title"] != "代码片段" or bool(_TECH.search(q["question"]))


def direct(q, docs):
    if q.get("multi"):
        return None
    key = _QUERY.fullmatch(q["question"].strip())
    found = _fields(docs).get(key[1].strip().lower()) if key else None
    if not found or found[1] not in q["options"]:
        return None
    _, value, source, line = found
    return dict(answer=value, source=source, quote=docs[source]["text"].splitlines()[line-1].strip())
