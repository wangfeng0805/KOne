"""Shared advisory checks. A search hit never authorises a write."""

import re
import unicodedata
from difflib import SequenceMatcher
from collections import Counter, defaultdict

from sqlalchemy import or_
from sqlalchemy.orm import lazyload
from sqlalchemy.orm import Session

from ..domain.text_rules import NUMBER_RE as _NUMBER, UUID_RE as _UUID, extract_numbers as _numbers
from ..models import TestCase
from . import cases, expectations
from .modules import module_paths


def norm(text):
    return re.sub(r"[\s，。！、,;；:：()（）]+", "", unicodedata.normalize("NFKC", text or "").lower())


def _uuid_key(value):
    return value.lower().replace("–", "-").replace("—", "-")


# Mask indices and explicit document pointers neither set nor substantiate business values.
_REFERENCE = re.compile(
    r"【已脱敏(?:标识|密钥)\d+】|(?:禅道)?需求\s*#\d+|"
    r"正文图片\s*\d+(?:\s*第\s*\d+\s*项)?|(?:需求文档|需求表格|表格|原文)\s*第\s*\d+\s*行"
)


def quality(data: dict, evidence: str = "") -> list[str]:
    issues = []
    if not (data.get("precondition") or "").strip():
        issues.append("前置条件 · 请核对账号、数据和配置，若无限制可注明无")
    if not data.get("steps"):
        issues.append("步骤 · 补充可执行的操作和预期")
    for i, s in enumerate(data.get("steps") or [], 1):
        prefix = f"第 {i} 步 · "
        expected = norm(s.get("expected"))
        if not norm(s.get("step")):
            issues.append(prefix + "缺少操作，请注明操作对象")
        if not expected:
            issues.append(prefix + "缺少预期，请补充可观察的结果")
        elif re.fullmatch(
            r"(?:功能|操作|显示|页面|结果|系统)?(?:正常|正确|成功|符合预期|无异常|通过|ok|待定|待确认)",
            expected,
        ):
            issues.append(prefix + "预期含糊，请写明状态、提示或数据变化")
        expected_text = s.get("expected") or ""
        basis = " ".join((evidence or "", data.get("precondition") or "", s.get("step") or ""))
        known_ids = {_uuid_key(value) for value in _UUID.findall(basis)}
        missing_ids = {_uuid_key(value) for value in _UUID.findall(expected_text)} - known_ids
        if missing_ids:
            issues.append(prefix + f"预期含 {len(missing_ids)} 个未在前置条件、操作或依据中找到的配置标识，请核对完整 ID 是否一致")
        known_numbers = _numbers(_REFERENCE.sub(" ", basis))
        for n in sorted(_numbers(_REFERENCE.sub(" ", expected_text)), key=lambda value: (float(value), value)):
            if n not in known_numbers:
                issues.append(prefix + f"请核实预期数值 {n} 的规则依据")
    return issues


def _codes(text):
    return set(re.findall(r"(?<!\d)0\d{3,}(?!\d)|(?<![a-z0-9])[a-z]{1,8}[-_]\d+", text))


def _grams(text):
    return {text[i : i + 2] for i in range(len(text) - 1)}


def _intent(text: str) -> str:
    """Canonicalize action variants while retaining negation, roles and business nouns."""
    text = re.sub(r"(?:仅|只)?选(?:择)?(?:一个|单个)|单选项?", "单选", text)
    text = re.sub(r"选(?:择)?多个|多选项?", "多选", text)
    text = re.sub(r"核对|检查|验证|进行|生效|结果|打开|进入|报表|^(?:在|按)", "", text)
    return text.replace("过滤", "筛选")


def _matches_intent(query, candidate):
    a, b = _intent(query), _intent(candidate)
    # Reorder explicit filter terms only. Reversing actor/object can change the rule.
    if a == b:
        return True
    terms = re.compile(r"单选|多选|筛选|[a-z]+[-_]?[0-9]+|[0-9]+")

    def signature(value):
        return (sorted(terms.findall(value)), sorted(t for t in terms.split(value) if t))

    return "筛选" in a and signature(a) == signature(b)


def _step_rules(steps):
    """Ignore rule order and transient step IDs, keep scope, position and exact outcome."""
    return {
        (i, *expectations.context(r.get("customer", ""), r.get("project", ""), r.get("environment", ""))):
            r["expected"].strip()
        for i, step in enumerate(steps)
        for r in step.get("expected_overrides") or []
    }


def comparison(data: dict, other: dict, semantic=0.0):
    """Return a rank, action and human-readable difference, or no candidate."""
    title, old = norm(data["title"]), norm(other["title"])
    pre, context = norm(data.get("precondition")), norm(other.get("precondition"))
    text, prior = title + pre, old + context
    ids, known = _codes(text), _codes(prior)
    overlap = len(_grams(title) & _grams(old))
    lexical = SequenceMatcher(None, title, old).ratio()
    aligned = ids == known and _matches_intent(text, prior)
    same_report = bool(ids & known) and ids == known and aligned
    score = max(lexical, semantic or 0)
    if not (
        title == old or aligned or (ids & known) or score >= 0.77 or (lexical >= 0.54 and overlap >= 2)
    ):
        return None
    differences = []
    for key, label in (("product", "产品"), ("module_name", "模块"), ("version", "适用版本")):
        a, b = norm(data.get(key)), norm(other.get(key))
        if a and b and a != b:
            differences.append(label + "不同")
    if ("多选" in _intent(text) and "单选" in _intent(prior)) or (
        "单选" in _intent(text) and "多选" in _intent(prior)
    ):
        differences.append("选择条件不同")
    if ids and known and ids != known:
        differences.append("业务编号不同")
    if pre and context and pre != context and not aligned:
        differences.append("前置条件不同")
    steps = other.get("steps") or []
    incoming = data.get("steps") or []
    requested = set(data.get("environments") or [])
    available = set(other.get("environments") or [])
    if available and requested and requested.isdisjoint(available):
        differences.append("适用环境不同")
    if differences:
        return score - 1, "新增", "、".join(differences) + "，仅供参考"
    # A universal candidate can cover an explicit target, but not vice versa.
    if available and (not requested or not requested.issubset(available)):
        differences.append("适用环境未完全覆盖")
    if _step_rules(incoming) != _step_rules(steps):
        differences.append("步骤定制预期不同")
    if differences:
        return score, "待确认", "、".join(differences) + "，请核对适用范围与规则"
    if not steps or not all(norm(s.get("step")) and norm(s.get("expected")) for s in steps):
        return score, "补充", "历史步骤或预期缺失"
    if incoming:
        diff = [
            label
            for key, label in (("step", "操作步骤"), ("expected", "预期结果"))
            if [norm(s.get(key)) for s in incoming] != [norm(s.get(key)) for s in steps]
        ]
        if diff:
            return score, "补充", "、".join(diff) + "有差异，请对照后确认"
    if aligned and (same_report or (pre == context and _intent(title) == _intent(old))):
        return 2, "复用", "业务对象、操作条件相符，请核对预期"
    if pre == context and (title == old or (incoming and lexical >= 0.65)):
        return 1.8, "复用", "场景匹配，步骤及预期完整，需人工确认"
    if known and not ids and title == old:
        return score, "待确认", "需明确适用报表或业务编号"
    if title == old and pre != context:
        return score, "待确认", "需确认前置条件和适用对象"
    return score, "补充", "描述相似，请核对操作和预期是否已覆盖"


def allowed(projects, project):
    if not project:
        return not projects or "*" in projects
    return "*" in projects or project in projects


def compare(
    db: Session,
    library_id: int,
    data: dict,
    *,
    project="",
    exclude_id=None,
    limit=5,
) -> list[dict]:
    title = data.get("title", "").strip()
    if not title:
        return []
    query = " ".join(
        [title, data.get("precondition") or ""]
        + [str(s.get(k) or "") for s in data.get("steps", []) for k in ("step", "expected")]
    ).strip()
    filters = {"library_id": library_id, "status": ["active"], "exclude_id": exclude_id}
    if project:
        filters["project"] = project
    found = cases.search(db, query, filters, top_k=30)
    scores = {h["id"]: h.get("similarity") or 0 for h in found}
    criteria = [TestCase.title == title, TestCase.id.in_(scores)]
    for code in sorted(_codes(norm(query)))[:8]:
        criteria.extend((TestCase.precondition.contains(code), TestCase.title.contains(code)))
    q = (
        db.query(TestCase)
        .options(lazyload(TestCase.attachments))
        .filter_by(library_id=library_id, status="active")
        .filter(or_(*criteria))
    )
    paths = module_paths(db, library_id)
    ranked = []
    for c in q:
        projects = getattr(c, "projects", []) or []
        if c.id == exclude_id or not allowed(projects, project):
            continue
        entry = {
            key: getattr(c, key)
            for key in (
                "id",
                "revision",
                "product",
                "module_name",
                "title",
                "precondition",
                "steps",
                "environments",
                "version",
                "bug_ids",
            )
        }
        rank = comparison(data, entry, scores.get(c.id, 0))
        if not rank:
            continue
        score, action, reason = rank
        ranked.append(
            (
                score,
                dict(
                    entry,
                    action=action,
                    reason=reason,
                    projects=projects,
                    module_path=paths.get(c.module_id, ""),
                    similarity=scores.get(c.id, 0),
                ),
            )
        )
    ranked.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
    result = [pair[1] for pair in ranked[:limit]]
    if len(result) > 1 and ranked[0][0] == ranked[1][0] and result[0]["action"] == "复用":
        for score, entry in ranked:
            if score == ranked[0][0]:
                entry.update(action="待确认", reason="多个候选匹配，请核对业务对象和步骤")
    return result


def inspect_case(db, library_id, data, exclude_id=None):
    projects = data.get("projects") or [""]
    hits = {}
    for project in projects:
        for h in compare(db, library_id, data, project=project, exclude_id=exclude_id):
            hits[h["id"]] = h
    return {"quality": quality(data), "similar": list(hits.values())[:5]}


class ImportCheck:
    """Use the same comparison rules, shortlisting by character pairs to avoid a model call per row."""

    def __init__(self, db, library_id):
        self.postings = defaultdict(list)
        self.exact = defaultdict(list)
        self.records = {}
        self.db = db
        query = db.query(TestCase.id, TestCase.title).filter_by(library_id=library_id, status="active")
        for key, title in query:
            self.index(-key, norm(title))

    def index(self, key, title):
        self.exact[title].append(key)
        for gram in _grams(title):
            self.postings[gram].append(key)

    def check(self, row, data):
        issues = quality(data)
        key = norm(data["title"])
        shortlist = Counter()
        for gram in _grams(key):
            if len(self.postings[gram]) < 500:
                shortlist.update(self.postings[gram])
        keys = list(
            dict.fromkeys(self.exact[key] + [k for k, count in shortlist.most_common(24) if count >= 2])
        )
        needed = [-k for k in keys if k < 0 and k not in self.records]
        if needed:
            cols = ("id", "title", "product", "module_name", "version", "precondition", "steps", "projects", "environments")
            for i in range(0, len(needed), 500):
                query = self.db.query(*(getattr(TestCase, col) for col in cols))
                for record in query.filter(TestCase.id.in_(needed[i : i + 500])):
                    self.records[-record.id] = record._asdict()
        results = []
        for k in keys:
            rec = self.records.get(k)
            if not rec or not any(allowed(rec["projects"], p) for p in (data.get("projects") or [""])):
                continue
            rank = comparison(data, rec)
            if rank:
                place = f"同批第 {k} 行" if k > 0 else f"库内 #{-k}"
                results.append((rank[0], k > 0, f"{place} · {rank[1]} · {rank[2]}"))
        for same_file in (True, False):
            issues.extend(
                [msg for _, local, msg in sorted(results, reverse=True) if local == same_file][:3]
            )
        self.index(row, key)
        self.records[row] = dict(data, projects=data.get("projects", []))
        return issues
