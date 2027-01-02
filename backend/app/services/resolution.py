"""Resolve one newly built delegation card. Model proposals never become instructions."""
from collections import Counter
import re

from fastapi import HTTPException

from ..ai_platform.gateway import evidence
from ..domain.enums import MatrixAction
from ..domain.text_rules import (
    ADDRESS_RE,
    GENERIC_ANCHORS as _GENERIC,
    MANUAL_DECISION_RE as _MANUAL,
    NEGATION_RE as _NEGATION,
    SENTENCE_SPLIT_RE as _SENTENCE,
    SOURCE_BUDGET,
    UNCERTAIN_RE as _UNCERTAIN,
    extract_anchors as _anchors,
    find_rule_conflicts,
    has_unverified_address,
    image_addresses,
    mask_known_addresses,
)
from . import advice, coverage, fact_check, job_process, matrix, process_sources, qa_model

# Bound each request and re-check against the full sources, including omitted passages.
_BATCH = 12


def _documents(db, job):
    docs = coverage.job_sources(db, job, original=True)
    return {f"doc:{k}": dict(id=f"doc:{k}", title=title, text=text) for k, (title, text) in docs.items()
            if text}


def load_documents(db, job):
    return _documents(db, job)


def ocr_addresses(documents):
    return image_addresses({k: (d.get("title", ""), d["text"]) for k, d in documents.items()})


def _relevant(items, sources):
    if sum(len(s["text"]) for s in sources.values()) <= SOURCE_BUDGET:
        return sources
    # Keep whole, related sentences with their original IDs. Never cut a negation
    # or choose the first document when the related evidence itself is too large.
    anchors = [_anchors(item.get("question") or item.get("point") or "") for item in items]
    narrowed = {}
    remaining = SOURCE_BUDGET
    for key, source in sources.items():
        chunks = dict.fromkeys(sentence for sentence, terms in _sentences({key: source})
                               if any(a and len(a & terms) >= min(2, len(a)) for a in anchors))
        if chunks:
            text = "\n".join(chunks)
            remaining -= len(text)
            if remaining < 0:
                return {}
            narrowed[key] = dict(source, text=text)
    return narrowed


def _proposals(stage, items, sources):
    if not items:
        return {}
    addresses = ocr_addresses(sources)
    sources = _relevant(items, sources)
    if not sources:
        return {}
    with evidence(key[5:] for key in sources if key.startswith("rule:")):
        payload = dict(stage=stage, items=items, sources=list(sources.values()))
        result = qa_model.ask("resolve", mask_known_addresses(payload, addresses))
    rows = result.get("decisions") if isinstance(result, dict) and set(result) == {"decisions"} else None
    if not isinstance(rows, list):
        return {}
    rows = [r for r in rows if isinstance(r, dict) and isinstance(r.get("id"), str)]
    counts = Counter(r["id"] for r in rows)
    fields = {"answer"} if stage == "decision" else {"action", "case_id"}
    allowed = {"id", "source", "quote"} | fields
    return {r["id"]: r for r in rows if counts[r["id"]] == 1 and r.keys() <= allowed}


def _sentences(sources):
    seen = set()
    for source in sources.values():
        for s in _SENTENCE.split(source["text"]):
            sentence = s.strip()
            if sentence and sentence not in seen:
                seen.add(sentence)
                yield sentence, _anchors(sentence)


def _opposed(quote, sentences):
    terms = _anchors(quote)
    for sentence, other in sentences:
        if sentence == quote or len(terms & other) < max(2, min(len(terms), len(other)) * 0.6):
            continue
        if bool(_NEGATION.search(quote)) != bool(_NEGATION.search(sentence)):
            return True
        if find_rule_conflicts(dict(point=quote), [dict(id="other", text=sentence)]):
            return True
    return False


def _citation(proposal, subject, sources):
    key, quote = proposal.get("source"), proposal.get("quote")
    if not isinstance(key, str) or key not in sources or not isinstance(quote, str):
        return None
    text = sources[key]["text"]
    if not 4 <= len(quote.strip()) <= 300 or quote not in text or has_unverified_address(text, quote):
        return None
    terms = _anchors(subject)
    if not terms or len(terms & _anchors(quote)) < min(2, len(terms)):
        return None
    # Do not let a substring omit a negation, uncertainty or a limiting condition.
    lines = [s.strip() for s in _SENTENCE.split(text) if quote.rstrip("。；;！") in s]
    if not lines or any(_UNCERTAIN.search(s) or len(s) > 300 for s in lines) or len(set(lines)) != 1:
        return None
    sentence = lines[0]
    if sentence != quote.rstrip("。；;！").strip() or _opposed(sentence, _sentences(sources)):
        return None
    if key.startswith("rule:"):
        return "公司知识库规则 " + key[5:]
    line = text.count("\n", 0, text.index(quote)) + 1
    return f"{sources[key]['title']} · 第 {line} 行"


def verify_citation(proposal, subject, sources):
    return _citation(proposal, subject, sources)


def _record(card, subject, answer, basis):
    card["auto_decisions"].append(dict(subject=subject, answer=answer, basis=basis))


def _supports(q, values, quote, docs):
    options = q["options"]
    if any(not isinstance(v, str) or v not in options for v in values):
        return False
    if not q.get("multi") and set(options) == {"是", "否"}:
        # A yes/no cannot be inferred from a keyword. Require the entire assertion,
        # including conditions, to be identical after replacing the question marker.
        question = advice.norm(q["question"]).rstrip("?")
        if question.count("是否") != 1 or _NEGATION.search(question):
            return False
        return question.replace("是否", "" if values[0] == "是" else "不") == advice.norm(quote)
    if _NEGATION.search(quote) or len(set(values)) != len(values):
        return False
    if any(len(v) < 2 or v not in quote or _UNCERTAIN.search(v)
           or re.search(r"(?:非|不)" + re.escape(v), quote) for v in values):
        return False
    return not any(other in src["text"] for other in options if other not in values for src in docs.values())


def questions(db, job, card):
    """Prefill only offered answers supported by a directly cited requirement."""
    qs = card["questions"]
    docs = _documents(db, job)
    counts = Counter(q["id"] for q in qs)
    addresses = ocr_addresses(docs)
    eligible = [q for q in qs if counts[q["id"]] == 1 and not _MANUAL.search(q["question"])
                and mask_known_addresses(q, addresses) == q]
    sources, validate = fact_check.inspect(db, job, card, eligible, docs)
    scope = matrix.context(dict(project=job.state.get("project", ""), confirmed=card))
    matches = process_sources.knowledge(key[5:] for key in sources if key.startswith("rule:"))
    if matches:
        job_process.mark("查找待确认问题的依据", "已匹配相关知识，逐项核对适用条件。",
                         sources=process_sources.collect(db, job, "match", matches, scope=scope))
    unresolved = [q for q in eligible if not fact_check.direct(q, sources)]
    proposals = _proposals("decision", unresolved, sources)
    current = validate()
    card["answer_rules"] = {}
    card.update(_answers={}, auto_decisions=[], pending_ids=[q["id"] for q in qs])
    answers = []
    for q in eligible:
        docs = current(q)
        direct = fact_check.direct(q, docs)
        proposal = direct or proposals.get(q["id"], {})
        if not fact_check.permitted(q, proposal, docs):
            continue
        quote = proposal.get("quote")
        if not isinstance(quote, str) or has_unverified_address(docs[proposal["source"]]["text"], quote):
            continue
        subject = direct["quote"] if direct else q["question"]
        basis = _citation(proposal, subject, docs)
        answer = proposal.get("answer")
        values = answer if q.get("multi") else [answer]
        if not basis or not isinstance(values, list) or not values:
            continue
        if not _supports(q, values, proposal["quote"], docs):
            continue
        if proposal["source"].startswith("rule:"):
            card["answer_rules"][q["id"]] = proposal["source"][5:]
            basis = docs[proposal["source"]]["title"] + " " + proposal["source"][5:]
        card["_answers"][q["id"]] = answer
        card["pending_ids"].remove(q["id"])
        value = "、".join(values)
        _record(card, q["question"], value, basis)
        answers.append(dict(id=q["id"], question=q["question"], answer=value))
    if card["answer_rules"]:
        cited = process_sources.knowledge(card["answer_rules"].values())
        job_process.mark("引用知识库规则确认问题", f"已核对 {len(cited)} 项问题的规则依据。",
                         sources=process_sources.collect(db, job, "cite", cited, scope=scope))
    return answers


def _candidate(db, job, row):
    """The agent can confirm a single deterministic recommendation, never rerank a tie."""
    if row.get("action") not in ("复用", "补充"):
        return None
    options = [c for c in row.get("candidates", []) if c["action"] in ("复用", "补充")]
    if len(options) != 1 or options[0]["id"] != row.get("case_id"):
        return None
    ref = options[0]
    if row["action"] == "复用" and ref["action"] != "复用":
        return None
    try:
        case = matrix.check_reference(db, job, ref)
    except HTTPException:
        return None
    return dict(id=case.id, revision=case.revision, title=case.title,
                precondition=case.precondition, steps=case.steps)


def _item(db, job, row, rules):
    ids = row.get("suggestions", [])
    if (row.get("exclusion") or row.get("dimension") in ("资料缺失", "范围确认")
            or _MANUAL.search(row["point"]) or any(k not in rules for k in ids)
            or matrix.point_conflicts(row, rules)):
        return None
    action = row["action"]
    if action == "待确认" and row.get("unclear") and not row.get("candidates"):
        action = "新增"
    elif action not in ("新增", "复用", "补充"):
        return None
    candidate = _candidate(db, job, row)
    if action in ("复用", "补充") and not candidate:
        return None
    return dict(id=row["id"], point=row["point"], action=action, candidate=candidate,
                rules=["rule:" + k for k in ids], unclear=bool(row.get("unclear")),
                expected=row.get("expected", ""), operation=row.get("operation", ""))


def _apply(db, job, row, item, proposal, sources, card):
    action = item["action"]
    if proposal.get("action") != action:
        return False
    basis = _citation(proposal, row["point"], sources)
    if not basis:
        return False
    key, quote = proposal["source"], proposal["quote"]
    ids = row.get("suggestions", [])
    if ids:
        if key not in item["rules"]:
            return False
        current = matrix.evidence(db, job, ids, strict=False, points=[row])
        if any(k not in current or current[k]["text"] != sources["rule:" + k]["text"] for k in ids):
            return False
    elif not key.startswith("doc:"):
        return False
    if find_rule_conflicts(row, [dict(id=key, text=quote)]):
        return False
    if action == MatrixAction.SUPPLEMENT and row.get("expected") and advice.norm(row["expected"]) not in advice.norm(quote):
        return False
    candidate = item["candidate"]
    if candidate:
        if (type(proposal.get("case_id")) is not int or proposal["case_id"] != candidate["id"]
                or _candidate(db, job, row) != candidate):
            return False
        history = [candidate["title"], *(step.get("expected") or "" for step in (candidate["steps"] or []))]
        if any(find_rule_conflicts(dict(point=quote), [dict(id="case", text=text)]) for text in history):
            return False
        basis += f" · 历史用例 #{candidate['id']}（版本 {candidate['revision']}）"
    elif proposal.get("case_id") is not None:
        return False
    if row.get("unclear"):
        # Only a source fragment or a revocable pointer becomes a clarification. Never copy
        # enterprise passage text into durable job history, or waive uncertainty via confirm_new.
        if ids:
            row.update(auto_rule_id=key[5:], clarification="已核对" + basis)
        else:
            row["clarification"] = quote + "（" + basis + "）"
        row.update(unclear=False, requires_clarification=True)
    if action == "补充":
        row["gap"] = row.get("expected") or row["point"]
    row.update(action=action, selected=True, case_ids=[candidate["id"]] if candidate else [],
               evidence_ids=[key[5:]] if ids else [], reason="小卡已核对 · " + basis)
    _record(card, row["id"], action, basis)
    return True


def points(db, job, card, *, check_access=None):
    rows = card["items"]
    docs = _documents(db, job)
    addresses = ocr_addresses(docs)
    if job.state.get("delivery_review"):
        # An OCR example must never decide another rule or be auto-confirmed itself.
        docs = {key: d for key, d in docs.items() if not d["title"].startswith("Figma《")}
    sentences = list(_sentences(docs))
    card.update(pending_ids=[], auto_decisions=[])
    review = []
    for row in rows:
        if job.state.get("delivery_review") and row.get("source", "").startswith("Figma《"):
            card["pending_ids"].append(row["id"])
            continue
        # A generated scope summary or fallback can repeat a misread address
        # without citing the image line. It must never advance automatically.
        text = " ".join(str(row.get(k) or "") for k in ("point","source","operation","expected")).lower()
        if addresses and addresses.intersection(ADDRESS_RE.findall(text)):
            row.update(selected=False, unclear=True, action=MatrixAction.PENDING, reason="请对照正文原图核实识别出的地址。")
            card["pending_ids"].append(row["id"])
            continue
        plain = row["action"] == "新增" and not row.get("unclear") and not row.get("suggestions")
        if plain and row["selected"] and not row.get("exclusion"):
            if not (_MANUAL.search(row["point"]) or _UNCERTAIN.search(row["point"])
                    or _opposed(row["point"], sentences)):
                continue
        else:
            review.append(row)
        card["pending_ids"].append(row["id"])
        row["selected"] = False
    for offset in range(0, len(review), _BATCH):
        if check_access:
            check_access(db, job)
        group = review[offset:offset + _BATCH]
        rules = matrix.suggested_sources(db, job, group)
        items = {p["id"]: item for p in group if (item := _item(db, job, p, rules))}
        sources = dict(docs)
        for item in items.values():
            for key in item["rules"]:
                sources[key] = dict(id=key, text=rules[key[5:]]["text"])
        proposals = _proposals("coverage", mask_known_addresses(list(items.values()), addresses),
                               mask_known_addresses(sources, addresses))
        cited = []
        for row in group:
            key = row["id"]
            if key in items and key in proposals and _apply(db, job, row, items[key], proposals[key], sources, card):
                card["pending_ids"].remove(key)
                cited.extend(process_sources.knowledge(row.get("evidence_ids", [])))
        if cited:
            job_process.mark("引用规则核对测试点", f"已核对 {len(cited)} 个测试点的规则依据。",
                             sources=process_sources.collect(db, job, "cite", cited))
