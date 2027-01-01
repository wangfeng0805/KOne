"""Advisory pre-review of delegated drafts. Never opens a tool or writes a case."""
import json
import re
from copy import deepcopy

from fastapi import HTTPException

from ..ai_platform.gateway import evidence
from ..domain.cards import card_of
from ..domain.text_rules import (
    ADDRESS_RE,
    MANUAL_DECISION_RE,
    OCR_MARK,
    SENTENCE_SPLIT_RE,
    find_rule_conflicts,
    mask_known_addresses,
    split_lines,
)
from . import advice, delegation, draft_repair, matrix, resolution
from .turn_guard import StaleTurn

_BATCH = 6
_UI_REPORT = re.compile(r"页面|交互|保存|回显|按钮|界面")
_POINT_FIELDS = ("id", "point", "source", "action", "dimension", "business_object",
                 "operation", "precondition", "expected", "clarification", "gap", "source_sentence",
                 "source_constraints")
_AMBIGUOUS = re.compile(r"(?:操作|页面|功能|显示|系统|结果)?(?:正常|成功|符合预期|正确|无异常|通过|ok|待定|待确认)?")
_NEGATIVE = re.compile(r"超时|失败|异常|无效|报错|错误|禁止|拒绝|不允许|不可|不能|不足|中断|越权|未授权|过期")


def _ask(payload):
    from . import qa_model
    return qa_model.ask("review", payload)


def _fields(row, names):
    return {name: row[name] for name in names if name in row}


def _case(row):
    # Do not expose uploaded files, URLs, unselected candidates or tool metadata.
    return dict(_fields(row, ("draft_id", "point_ids", "title", "precondition", "priority")),
                steps=[_fields(s, ("step", "expected", "level")) for s in row.get("steps") or []])


def _point(row):
    return dict(_fields(row, _POINT_FIELDS),
                evidence=[_fields(rule, ("id", "text")) for rule in row["evidence"]],
                references=[_case(case) for case in row["references"]])


_LOCATION = re.compile(
    r"(.+?)(?: · 字符 (\d+)–(\d+))? · (?:第 (\d+) 行|片段 (\d+)) · (.+)", re.S
)


def _image_answer(body, offset, sentence):
    """Keep a short OCR answer with its numbered question, never another image or field."""
    if not re.fullmatch(r"[\w+ ./()-]{1,50}", sentence):
        return sentence
    parts = OCR_MARK.split(body[:offset])
    if len(parts) < 2:
        return sentence
    lines = parts[-1].rstrip(" \t").splitlines()
    for i, row in enumerate(reversed(lines[-5:]), 1):
        if not row.strip() or re.search(r"[:：|]", row) or ADDRESS_RE.search(row):
            break
        if re.match(r"^\s*\d+[.、)]\s+", row):
            question = " ".join(x.strip() for x in lines[-i:])
            if len(question) <= 400:
                return question + "\n" + sentence
            break
    return sentence


def _sentence(point, documents):
    """Resolve a coverage excerpt within its original window, retaining conditions and negations."""
    match = _LOCATION.fullmatch(point.get("source") or "")
    if not match:
        return ""
    title, start, stop, line, part, quote = match.groups()
    found = set()
    for doc in documents().values():
        if doc["title"] != title:
            continue
        body = doc["text"]
        left, right = int(start or 1) - 1, int(stop or len(body))
        if not 0 <= left < right <= len(body):
            continue
        window = body[left:right]
        if line:
            rows = window.split("\n")
            if not 0 < int(line) <= len(rows):
                continue
            item = rows[int(line) - 1]
            left += sum(len(s) + 1 for s in rows[:int(line) - 1])
        else:
            item = next((s for i, s in enumerate(split_lines(window), 1) if i == int(part)), "")
            if not item or window.count(item) != 1:
                continue
            left += window.index(item)
        excerpt = quote.rstrip("。；;！")
        if not excerpt or item.count(excerpt) != 1:
            continue
        # Recover complete sentence boundaries even at a window split.
        offset = left + item.index(excerpt)
        start_at = 0
        for boundary in SENTENCE_SPLIT_RE.finditer(body):
            if boundary.start() >= offset:
                break
            start_at = boundary.end()
        end_at = SENTENCE_SPLIT_RE.search(body, offset)
        sentence = body[start_at:end_at.start() if end_at else len(body)].strip()
        if excerpt in sentence:
            found.add(_image_answer(body, offset, sentence))
    if len(found) == 1:
        value = found.pop()
        if len(value) <= 600:
            return value
    return ""


def _format(draft):
    changed = False
    for obj, keys in [(draft, ("title", "precondition")),
                      *((s, ("step", "expected")) for s in draft.get("steps") or [])]:
        for key in keys:
            value = obj.get(key)
            if isinstance(value, str) and value != value.strip():
                obj[key] = value.strip()
                changed = True
    return changed


_ALIAS_AS_VALUE = re.compile(
    r"(?:显示|展示|回显|录入|填写|输入|粘贴|赋值|等于|为|[=:：])\s*(?:为|是)?\s*"
    r"(?:脱敏占位符|占位符|脱敏值)?\s*[“「]?(?:【已脱敏(?:标识|密钥)\d+】|脱敏(?:标识|密钥)\d+)"
)


def alias_as_value(draft):
    for step in draft.get("steps") or []:
        for field in ("step", "expected"):
            for clause in re.split(r"[，。；;,\n]", step.get(field) or ""):
                if _ALIAS_AS_VALUE.search(clause) and not re.search(r"禁止|不得|不应|不要|不能|不允许|不可|并非|不是", clause):
                    return True
    return False


def _local(draft, points):
    if not advice.norm(draft.get("title")):
        yield "缺少用例标题"
    steps = draft.get("steps") or []
    transcript = " ".join(s.get(k) or "" for s in steps for k in ("step", "expected"))
    expected = " ".join(s.get("expected") or "" for s in steps)
    if alias_as_value(draft):
        yield "脱敏占位符不能作为真实输入或预期显示值，请按同一环境的授权基准核对对应关系"
    basis = []
    for p in points:
        text = " ".join(p.get(k) or "" for k in (*matrix.FIELDS, "source"))
        # Document IDs, offsets, model suggestions and previous cases do not prove an expected value.
        clarification = "" if p.get("auto_rule_id") else p.get("clarification") or ""
        basis.extend([p["source_sentence"], clarification, *(rule["text"] for rule in p["evidence"])])
        if not p.get("clarification") and find_rule_conflicts(p, p["evidence"]):
            yield f'{p["id"]} 的引用规则有冲突，请核对适用范围'
        if p.get("unclear") and not p.get("clarification"):
            yield f'{p["id"]} 的规则仍需澄清'
        if _NEGATIVE.search(p.get("point") or "") and not _NEGATIVE.search(transcript):
            yield f'{p["id"]} 可能遗漏异常场景，请核对操作和结果'
        targets = [clarification] if clarification else [
            p["source_sentence"], p.get("expected") or text, *(rule["text"] for rule in p["evidence"])
        ]
        if expected and any(find_rule_conflicts({"expected": expected}, [{"id": p["id"], "text": target}])
                            for target in targets):
            yield f'步骤预期与 {p["id"]} 的数值或手续费规则冲突'
    # A table alone does not establish a screen or control, even if the model assumed one.
    if len(points) == 1 and not points[0].get("references") and not points[0].get("evidence"):
        source = points[0]["source_sentence"]
        text = " ".join([draft.get("title") or "", draft.get("precondition") or "", transcript])
        if not points[0].get("clarification") and draft_repair.unsupported_ui(text, source):
            yield "原文未说明草稿中的页面或交互方式，请核对配置入口和预期"
    for issue in advice.quality(draft, " ".join(basis)):
        if not issue.startswith("前置条件") or any(p.get("precondition") for p in points):
            yield issue


def _comments(values):
    return (isinstance(values, list) and len(values) <= 20 and
            all(isinstance(v, str) and 0 < len(v.strip()) <= 240 for v in values))


def _model(job, points, drafts, addresses=()):
    confirmed = job.state.get("confirmed") or {}
    payload = dict(requirement=job.title,
                   confirmed=_fields(confirmed, ("selected_scopes", "answers", "custom_note")),
                   points=[_point(p) for p in points],
                   drafts=[_case(d) for d in drafts])
    try:
        with evidence(rule["id"] for p in points for rule in p["evidence"]):
            result = _ask(mask_known_addresses(payload, addresses))
    except (HTTPException, StaleTurn):
        raise
    except Exception:
        # Never copy model, network or provider exceptions into a job snapshot.
        return None
    if (not isinstance(result, dict) or set(result) - {"results", "issues"}
            or not _comments(result.get("issues", [])) or not isinstance(result.get("results"), list)):
        return None
    remaining = {d["draft_id"] for d in drafts}
    by_id = {}
    for row in result["results"]:
        if (not isinstance(row, dict) or set(row) - {"draft_id", "issues", "fix_expected"}
                or not _comments(row.get("issues")) or not isinstance(row.get("draft_id"), str)
                or row["draft_id"] not in remaining or not isinstance(row.get("fix_expected", ""), str)):
            return None
        remaining.remove(row["draft_id"])
        by_id[row["draft_id"]] = row
    if remaining:
        return None
    return by_id, result.get("issues", [])


def _safe_expected(draft, pins, value, documents):
    # Restrict repairs to the whole quoted action/result pair, never a substring of
    # a negation, a historical case, an unconfirmed rule or an alternative branch.
    steps = draft.get("steps") or []
    if len(draft.get("point_ids") or []) != 1 or len(pins) != 1 or len(steps) != 1 or not value:
        return False
    p, step = pins[0], steps[0]
    if (p.get("unclear") or p.get("clarification") or p.get("exclusion") or p["evidence"]
            or p["references"] or not p.get("operation") or p["operation"] != step.get("step")
            or value != p.get("expected") or _AMBIGUOUS.fullmatch(advice.norm(value))
            or not _AMBIGUOUS.fullmatch(advice.norm(step.get("expected")))):
        return False
    source = (p.get("source") or "").rsplit(" · ", 1)[-1]
    if re.search(r"[?？]|待定|待确认|或者|可能", source):
        return False
    if not re.fullmatch(re.escape(p["operation"]) + r"[，,：:、\s]+" + re.escape(value) + r"[。.]?", source):
        return False
    # The excerpt on a point can truncate a condition or start mid-sentence.
    docs = documents()
    quote = source.rstrip("。")
    lines = {sentence.strip() for doc in docs.values() for sentence in SENTENCE_SPLIT_RE.split(doc["text"])
             if p["operation"] in sentence}
    if p.get("source_sentence") != quote or lines != {quote}:
        return False
    return any(resolution.verify_citation({"source": key, "quote": quote}, p["operation"], docs)
               for key in docs if quote in docs[key]["text"])


def remove_exact_repeats(drafts):
    """Only collapse identical generated records with identical provenance."""
    unique = {}
    for draft in drafts:
        content = {k: v for k, v in draft.items() if k not in ("draft_id", "quality", "assertions")}
        unique.setdefault(json.dumps(content, ensure_ascii=False, sort_keys=True), draft)
    removed = len(drafts) - len(unique)
    drafts[:] = unique.values()
    return removed


def image_address_in_draft(draft, addresses):
    text = " ".join([draft.get("title") or "", draft.get("precondition") or "",
                     *(step.get(k) or "" for step in draft.get("steps", []) for k in ("step", "expected"))])
    return bool(addresses.intersection(ADDRESS_RE.findall(text.lower())))


def review(db, job, points, drafts):
    """Recheck each candidate against its authorized pins, independent of generation."""
    issues, fixed, seen, covered = [], set(), {}, set()
    repairs, repair_attempted, skipped = [], 0, {}
    model_available = True
    by_id = {p["id"]: p for p in points}

    def flag(key, message):
        issues.append(dict(draft_id=key, message=message))

    for draft in drafts:
        key = draft["draft_id"]
        if _format(draft):
            fixed.add(key)
        ids = draft.get("point_ids") or []
        if not ids:
            flag(key, "草稿没有关联测试点")
        for pid in ids:
            if pid not in by_id:
                flag(key, f"关联的 {pid} 不在本次生成范围")
            else:
                covered.add(pid)
    for pid in sorted(by_id.keys() - covered):
        flag("", f"{pid} 缺少对应的用例草稿")

    def check_current():
        if db is not None:
            delegation.check_access(db, job)
            matrix.ensure_current(db, job, card_of(job, "coverage"))

    def resolve(batch):
        nonlocal sources
        check_current()
        ids = dict.fromkeys(pid for d in batch for pid in d.get("point_ids") or [] if pid in by_id)
        attached = matrix.attach_context(db, job, [by_id[k] for k in ids])
        for point in attached:
            links = []
            if db is not None and point.get("_citation"):
                if sources is None:
                    from .point_evidence import Sources
                    sources = Sources(db, job, card_of(job, "coverage"))
                links = sources.point(point)
            point["source_sentence"] = links[0][1] if links else _sentence(point, documents)
            if len(links) > 1:
                point["source_constraints"] = [quote for _, quote in links[1:]]
        return attached

    sources = None
    originals = None

    def documents():
        nonlocal originals
        if originals is None:
            originals = resolution.load_documents(db, job)
        return originals

    initial = list(issues)
    addresses = set()
    for start in range(0, len(drafts), _BATCH):
        batch = drafts[start:start+_BATCH]
        attached = resolve(batch)
        linked = {p["id"]: p for p in attached}
        if start == 0 and (job.state.get("attachment_ids") or job.state.get("delivery_review")):
            addresses = sources.addresses if sources else resolution.ocr_addresses(documents())
        answer = _model(job, attached, batch, addresses)
        if answer is None:
            model_available = False
        results, global_issues = answer or ({}, [])
        for message in global_issues:
            flag("", message)
            initial.append(issues[-1])
        proposals, rewrite, findings = {}, [], {}
        pins = {d["draft_id"]: [linked[k] for k in d.get("point_ids") or [] if k in linked] for d in batch}
        for draft in batch:
            key = draft["draft_id"]
            row = results.get(key, {})
            reported = list(row.get("issues", []))
            local = list(_local(draft, pins[key]))
            # Prefer the model's specific wording over an equivalent local UI alert.
            if any(_UI_REPORT.search(msg) for msg in reported):
                local = [msg for msg in local if not msg.startswith("原文未说明草稿中的页面")]
            findings[key] = list(dict.fromkeys(reported + local))
            initial.extend(dict(draft_id=key, message=m) for m in findings[key])
            # Batch warnings remain visible even if an independent per-draft rewrite succeeds.
            if not row or any(MANUAL_DECISION_RE.search(issue) for issue in global_issues):
                continue
            value = row.get("fix_expected")
            if value:
                if not global_issues and not row["issues"] and _safe_expected(draft, pins[key], value, documents):
                    candidate = deepcopy(draft)
                    candidate["steps"][0]["expected"] = value
                    if not list(_local(candidate, pins[key])):
                        proposals[key] = candidate
            elif draft_repair.eligible(draft, pins[key], findings[key], documents):
                rewrite.append(dict(draft=_case(draft), point=_point(pins[key][0]), issues=findings[key]))

        # One bounded rewrite. Generated text is untrusted and cannot change draft metadata.
        if rewrite:
            check_current()
            repair_attempted += len(rewrite)
            suggestions = draft_repair.suggestions(mask_known_addresses(rewrite, addresses))
            if suggestions is None:
                model_available = False
            originals_by_id = {draft["draft_id"]:draft for draft in batch}
            for item in rewrite:
                key = item["draft"]["draft_id"]
                if suggestions is None:
                    skipped[key] = "修订结果不可用"
                elif key not in suggestions:
                    skipped[key] = "模型未提出修订"
                else:
                    candidate, reason = draft_repair.candidate(
                        originals_by_id[key], suggestions[key], pins[key][0], job.state.get("confirmed") or {})
                    if not candidate:
                        skipped[key] = reason
                    elif list(_local(candidate, pins[key])):
                        skipped[key] = "未通过本地质量检查"
                    else:
                        proposals[key] = candidate

        # A fresh, isolated call only sees corrected candidates, never the first verdict.
        approved = set()
        if proposals:
            candidates = list(proposals.values())
            checked = _model(job, resolve(candidates), candidates, addresses)
            if checked is None:
                model_available = False
            else:
                checks, common = checked
                for message in common:
                    flag("", message)
                for key, row in checks.items():
                    if not common and not row["issues"] and not row.get("fix_expected"):
                        approved.add(key)
                    elif results[key].get("fix_expected"):
                        for message in row["issues"]:
                            flag(key, message)

        for draft in batch:
            key = draft["draft_id"]
            value = results.get(key, {}).get("fix_expected")
            if key in approved:
                draft.update(proposals[key])
                if "quality" in draft:
                    draft["quality"] = advice.quality(draft, pins[key][0]["source_sentence"])
                fixed.add(key)
                repairs.append(dict(draft_id=key, point_ids=draft["point_ids"],
                                    kind="expected" if value else "rewrite"))
            else:
                if key in proposals and not value:
                    skipped[key] = "未通过独立复核"
                if value:
                    flag(key, "预期修正建议缺少完整依据或未通过复核，已保留原文")
                for message in findings[key]:
                    flag(key, message)

    # Compare final content across batches. Preserve all drafts and their traceability.
    titles = {}
    for index, draft in enumerate(drafts, 1):
        key = draft["draft_id"]
        signature = (advice.norm(draft.get("title")), advice.norm(draft.get("precondition")),
                     tuple((advice.norm(s.get("step")), advice.norm(s.get("expected")))
                           for s in draft.get("steps") or []))
        if addresses and image_address_in_draft(draft, addresses):
            flag(key, "草稿使用了正文图片识别的地址，请对照原图核实后再使用")
        title = signature[0]
        if signature in seen:
            flag(key, f"与第 {seen[signature]} 条草稿疑似重复，请核对场景")
        else:
            if title and title in titles and set(draft.get("point_ids") or []).isdisjoint(
                    drafts[titles[title]-1].get("point_ids") or []):
                flag(key, f"与第 {titles[title]} 条草稿同名，请核对测试点归属及场景是否重复")
            seen[signature] = index
        titles.setdefault(title, index)
    status = "attention" if issues else "passed" if model_available else "unavailable"
    return dict(status=status, checked=len(drafts), fixed=len(fixed), issues=issues, model_available=model_available,
                initial_issues=initial, repair_attempted=repair_attempted, repairs=repairs,
                repair_skipped=[dict(draft_id=k, reason=v) for k,v in skipped.items()])
