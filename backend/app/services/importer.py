"""Excel / CSV 用例导入，兼容禅道导出格式与常见个人模板。"""
import csv
import html
import io
import json
import re
from collections import defaultdict, deque
from collections.abc import Iterator
from types import SimpleNamespace

from fastapi import HTTPException
from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import Cell, ILLEGAL_CHARACTERS_RE, WriteOnlyCell
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..models import CASE_TYPES, STAGES, TestCase
from ..schemas import Step
from . import cases as case_svc, case_steps, expectations, scope
from .modules import ensure_path, module_paths, path_parts

ALIASES = {
    "zentao_id": ["用例编号", "编号", "用例ID", "ID", "id"],
    "product": ["产品", "所属产品", "系统"],
    "module_name": ["模块名", "子模块"],
    "menu_l1": ["一级菜单"],
    "menu_l2": ["二级菜单"],
    "module": ["所属模块", "模块", "功能模块", "模块路径"],
    "title": ["用例标题", "用例名称", "标题", "测试点", "用例名"],
    "precondition": ["前置条件", "预置条件", "前提条件"],
    "steps": ["步骤", "用例步骤", "操作步骤", "测试步骤"],
    "expected": ["预期", "预期结果", "期望结果"],
    "keywords": ["关键字", "关键词"],
    "projects": ["适用项目", "所属项目", "项目", "projects"],
    "environments": ["适用环境", "环境", "environments"],
    "expected_overrides": ["定制预期", "expected_overrides"],
    "customer": ["客户", "所属客户", "customer"],
    "tags": ["标签", "用例标签", "tags"],
    "priority": ["优先级", "级别", "用例等级"],
    "case_type": ["用例类型", "类型", "测试类型"],
    "stage": ["适用阶段", "阶段"],
    "status": ["用例状态", "状态"],
    "version": ["版本", "所属版本", "适用版本", "用例版本"],
    "owner": ["由谁创建", "创建人", "维护人", "作者"],
    "requirement_ids": ["研发需求ID", "研发需求id", "相关需求", "需求ID", "研发需求", "需求编号", "需求"],
    "prd_doc": ["prod文档", "Prod文档", "PRD文档", "产品文档"],
    "design_doc": ["研发设计文档", "设计文档", "技术设计文档"],
    "bug_ids": ["相关Bug", "关联Bug", "Bug"],
}
_HEADER = {alias.strip().lower(): key for key, names in ALIASES.items() for alias in names}
_ZSTEP = re.compile(r"^\s*(\d+(?:\.\d+)*)(?:\.\s*(.*)|\s+(\S.*))$")
_FALLBACK_NUM = re.compile(r"^\s*(\d+(?:\.\d+)*)\s*[\.、\)）:：]\s*(.*)$")
_BR = re.compile(r"<br\s*/?>\s*\n?", re.I)
_PRIORITY = {"p0": 1, "p1": 1, "p2": 2, "p3": 3, "p4": 4, "高": 1, "中": 2, "低": 3,
             "最高": 1, "较高": 2, "一般": 3, "最低": 4, "①": 1, "②": 2, "③": 3, "④": 4}
_STATUS_MAP = {"正常": "active", "active": "active", "草稿": "draft", "待评审": "draft",
               "draft": "draft", "研究中": "investigate", "investigate": "investigate",
               "已废弃": "deprecated", "废弃": "deprecated", "deprecated": "deprecated"}


def clean_text(val) -> str:
    if val is None:
        return ""
    s = _BR.sub("\n", str(val))
    return html.unescape(s).replace("\r\n", "\n").replace("\r", "\n").strip()


def _parse_seq(text: str, allowed_seq: list[str] | None = None, allow_skip_top: bool = False) -> list[tuple[str, str]]:
    text = clean_text(text)
    if not text:
        return []
    items: list[list[str]] = []
    last_top = 0
    seq_idx = 0
    for line in text.split("\n"):
        if not line.strip():
            continue
        m = _ZSTEP.match(line)
        if m:
            num = m.group(1)
            rest = (m.group(2) if m.group(2) is not None else m.group(3) or "").strip()
            parts = [int(x) for x in num.split(".")]
            if allowed_seq is not None:
                is_valid = seq_idx < len(allowed_seq) and num == allowed_seq[seq_idx]
            elif len(parts) == 1:
                is_valid = parts[0] == last_top + 1 or (allow_skip_top and parts[0] > last_top)
            else:
                is_valid = parts[0] == last_top or (allow_skip_top and parts[0] == last_top + 1)
            if is_valid:
                if len(parts) == 1 or parts[0] > last_top:
                    last_top = parts[0]
                items.append([num, rest])
                seq_idx += 1
                continue
        if items:
            items[-1][1] = (items[-1][1] + "\n" + line.strip()).strip()
        else:
            last_top = 1
            items.append(["1", line.strip()])
    return [(n, t) for n, t in items]


def _fallback_numbered(text: str) -> list[tuple[str, str]]:
    text = clean_text(text)
    if not text:
        return []
    items: list[list[str]] = []
    for line in text.split("\n"):
        if not line.strip():
            continue
        m = _FALLBACK_NUM.match(line)
        if m:
            items.append([m.group(1), m.group(2).strip()])
        elif items:
            items[-1][1] = (items[-1][1] + "\n" + line.strip()).strip()
        else:
            items.append([str(len(items) + 1), line.strip()])
    return [(n, t) for n, t in items]


def parse_steps(steps_text: str, expected_text: str) -> list[dict]:
    ex_items = _parse_seq(expected_text, allow_skip_top=True)
    ex_seq = [n for n, _ in ex_items] if ex_items else None
    ex_set = set(ex_seq or [])
    ex_complete = bool(ex_seq) and all(n.rsplit(".", 1)[0] in ex_set for n in ex_seq if "." in n)
    steps = _parse_seq(steps_text, allowed_seq=ex_seq) if ex_complete else []
    if not steps or (ex_complete and len(steps) != len(ex_seq)):
        steps = _parse_seq(steps_text)
    if len(steps) <= 1 and _FALLBACK_NUM.search(clean_text(steps_text)):
        fb = _fallback_numbered(steps_text)
        if len(fb) > len(steps):
            steps = fb
            if not ex_items:
                ex_items = _fallback_numbered(expected_text)
    expected = dict(ex_items)
    if not steps and expected:
        steps = [(n, "") for n in expected]
    return [{"step": t, "expected": expected.get(n, ""), "level": min(n.count("."), 2)}
            for n, t in steps if t or expected.get(n, "")]


def parse_priority(v) -> int:
    s = clean_text(v).lower()
    if s.isdecimal() and len(s) < 20:
        return min(max(int(s), 1), 4)
    return _PRIORITY.get(s, 3)


def parse_stage(v: str) -> str:
    parts = [p.strip() for p in re.split(r"[,，;\n]+", clean_text(v)) if p.strip()]
    # 保留合法枚举值；若含自定义阶段名也原样保留
    seen = []
    for p in parts:
        if p not in seen:
            seen.append(p)
    return ",".join(seen)


def read_rows(filename: str, content: bytes) -> list[dict]:
    if filename.lower().endswith(".csv"):
        text = content.decode("utf-8-sig", errors="replace")
        rows = list(csv.reader(io.StringIO(text)))
    else:
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        ws = wb.worksheets[0]
        rows = [["" if c is None else str(c) for c in r] for r in ws.iter_rows(values_only=True)]
    best, best_hits = 0, 0
    for i, r in enumerate(rows[:10]):
        hits = sum(1 for c in r if str(c).strip().lower() in _HEADER)
        if hits > best_hits:
            best, best_hits = i, hits
    if best_hits < 2:
        raise ValueError("未识别到表头，至少需要包含「用例名称/用例标题」和「步骤」等列")
    header = [_HEADER.get(str(c).strip().lower()) for c in rows[best]]
    out = []
    for r in rows[best + 1:]:
        rec = {}
        for key, val in zip(header, r):
            if key and str(val).strip():
                rec[key] = str(val).strip()
        if rec:
            out.append(rec)
    return out


def _classification(row: dict) -> dict:
    result = {}
    if row.get("environments"):
        result["environments"] = expectations.normalize_environments(re.split(scope.SEPARATOR, row["environments"]))
    if row.get("tags"):
        result["tags"] = scope.normalize(re.split(scope.SEPARATOR, row["tags"]))
    if row.get("projects"):
        projects = scope.normalize(re.split(scope.SEPARATOR, row["projects"]), projects=True)
        customer = row.get("customer", "").strip()
        if customer:
            if "/" in customer or any("/" in p and not p.startswith(customer + "/") for p in projects):
                raise ValueError("客户与项目归属不一致")
            if scope.STANDARD in projects:
                raise ValueError("标准通用用例请将客户留空")
            projects = scope.normalize(
                [p if "/" in p else f"{customer}/{p}" for p in projects], projects=True)
        result["projects"] = projects
    return result


def _unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("定制预期中存在重复的步骤编号或字段")
    return obj


def _apply_overrides(data, text, previous):
    """Displayed step numbers refer to this workbook only. Never bind an old rule by position."""
    try:
        overrides = json.loads(text, object_pairs_hook=_unique_keys) if text else {}
    except (json.JSONDecodeError, RecursionError):
        raise ValueError("定制预期应为按步骤编号填写的 JSON 对象") from None
    if not isinstance(overrides, dict):
        raise ValueError("定制预期应为按步骤编号填写的 JSON 对象")
    prior = defaultdict(deque)
    for old in previous:
        prior[case_steps.content(old)].append(old.get("expected_overrides") or [])
    replacements = 0
    steps = data["steps"]
    for step, (number, _, _) in zip(steps, numbered_steps(steps)):
        matches = prior[case_steps.content(step)]
        saved = matches.popleft() if matches else None
        if number in overrides:
            rules = overrides.pop(number)
            if not isinstance(rules, list):
                raise ValueError(f"步骤 {number} 的定制预期应为列表")
            try:
                validated = Step(**step, expected_overrides=rules)
            except ValueError:
                raise ValueError(f"步骤 {number} 的定制预期无效，请核对适用范围和预期内容") from None
            step["expected_overrides"] = [r.model_dump() for r in validated.expected_overrides]
            if saved is None and rules:
                replacements += 1
        elif saved:
            step["expected_overrides"] = saved
    if overrides:
        raise ValueError("定制预期引用了不存在的步骤编号")
    if sum(bool(rules) for group in prior.values() for rules in group) > replacements:
        raise ValueError("含定制预期的步骤已变化，请在用例库核对或提供对应的定制预期")
    expectations.validate_case(data.get("projects", []), data.get("environments", []), steps)


def _identity(steps, projects, environments):
    return tuple(map(case_steps.content, steps)), frozenset(projects), frozenset(environments)


def _merge_overrides(steps, previous):
    """Without a stable ID only extend the matched standard steps, never replace or clear rules."""
    merged_any = False
    for step, old, (number, _, _) in zip(steps, previous, numbered_steps(steps)):
        saved = old.get("expected_overrides") or []
        incoming = step.get("expected_overrides") or []
        if not (saved or incoming):
            continue
        rules = {}
        for rule in [*saved, *incoming]:
            key = expectations.context(rule.get("customer", ""), rule.get("project", ""), rule.get("environment", ""))
            if key in rules and rules[key]["expected"] != rule["expected"]:
                raise ValueError(f"步骤 {number} 的定制预期与已有规则冲突，请在用例库核对后修改")
            rules[key] = rule
        if len(rules) > 64:
            raise ValueError(f"步骤 {number} 合并后定制预期超过 64 条，请在用例库核对")
        step["expected_overrides"] = list(rules.values())
        merged_any |= len(rules) != len(saved) or len(rules) != len(incoming)
    return merged_any


def _checked_step_files(existing, steps):
    """Apply the editor's exact step matching without dropping an attachment on reimport."""
    if not existing or not case_steps.file_ids(existing.steps):
        return steps
    previous = case_steps.read_steps(existing.steps, existing.id)
    matched = case_steps.prepare(steps, previous)
    retained = {row["step_id"] for row in matched}
    if any(row.get("attachment_ids") and row["step_id"] not in retained for row in previous):
        raise ValueError("带附件的步骤或预期已变化，请先在用例库核对附件归属")
    return matched


class _PreviewCases:
    """Simulate accepted rows in memory so preview sees both library and earlier file rows."""

    def __init__(self, db, library_id, rows, source):
        self.by_zid = {}
        self.by_content = defaultdict(dict)
        self.leaves = {}
        paths = module_paths(db, library_id)
        for mid in sorted(paths):
            self.leaves.setdefault(paths[mid].rsplit("/", 1)[-1], paths[mid])
        titles, ids = set(), set()
        for row in rows:
            zid = re.sub(r"\D", "", row.get("zentao_id", "")) if source == "zentao" else ""
            if zid:
                ids.add(zid)
            else:
                titles.add(clean_text(row.get("title"))[:512])
        query = db.query(TestCase.id, TestCase.title, TestCase.version, TestCase.precondition,
                         TestCase.module_id, TestCase.source, TestCase.zentao_id, TestCase.projects,
                         TestCase.environments, TestCase.steps, TestCase.revision,
                         TestCase.status).filter(TestCase.library_id == library_id)
        for field, values in [(TestCase.title, list(titles)), (TestCase.zentao_id, list(ids))]:
            for start in range(0, len(values), 500):
                for case in query.filter(field.in_(values[start:start + 500])).order_by(TestCase.id):
                    self._index(case, paths.get(case.module_id, ""))

    @staticmethod
    def _key(path, case):
        return (path, case.title, case.version, case.precondition,
                _identity(case.steps, case.projects, case.environments))

    def _index(self, case, path):
        key = self._key(path, case)
        self.by_content[key][case.id] = case
        if case.zentao_id:
            self.by_zid[case.zentao_id] = case, key

    def resolve(self, path):
        parts, shorthand = path_parts(path)
        if shorthand and parts[0] in self.leaves:
            return self.leaves[parts[0]]
        return "/" + "/".join(parts) if parts else ""

    def lookup(self, path, zid, data):
        if zid:
            return self.by_zid[zid][0] if zid in self.by_zid else None
        key = (path, data["title"], data["version"], data["precondition"],
               _identity(data["steps"], data.get("projects", []), data.get("environments", [])))
        return next(iter(self.by_content.get(key, {}).values()), None)

    def remember(self, path, zid, data, existing, source, row):
        current = ""
        for part in filter(None, path.split("/")):
            current += "/" + part
            self.leaves.setdefault(part, current)
        if existing and existing.zentao_id:
            del self.by_content[self.by_zid[existing.zentao_id][1]][existing.id]
        case = SimpleNamespace(id=existing.id if existing else -row,
                               zentao_id=existing.zentao_id if existing else zid,
                               source=existing.source if existing else source,
                               revision=None, status=data["status"],
                               title=data["title"], version=data["version"], precondition=data["precondition"],
                               projects=data.get("projects", []), environments=data.get("environments", []),
                               steps=data["steps"])
        self._index(case, path)


def import_rows(db: Session, library_id: int, rows: list[dict], user: str,
                status: str = "active", source: str = "import", dry_run: bool = False,
                default_module: str = "", actor: str = "", filename: str = "",
                plan: dict | None = None) -> dict:
    result = {"total": len(rows), "created": 0, "updated": 0, "skipped": 0, "errors": [], "preview": []}
    from .advice import ImportCheck
    from .modules import split_hierarchy
    checker = ImportCheck(db, library_id) if dry_run else None
    result["warnings"] = []
    created_ids = []
    preview_cases = _PreviewCases(db, library_id, rows, source) if dry_run else None
    for i, r in enumerate(rows, start=1):
        i = r.get("_line", i)
        title = clean_text(r.get("title", ""))
        if not title:
            result["errors"].append(f"第 {i} 行：缺少用例名称")
            continue
        explicit_levels = [clean_text(r.get(k)) for k in ("product", "module_name", "menu_l1", "menu_l2")]
        if any(explicit_levels):
            module_path = "/" + "/".join(x for x in explicit_levels if x)
        else:
            module_path = clean_text(r.get("module")) or default_module
        case_type = clean_text(r.get("case_type")) or "功能测试"
        row_status = _STATUS_MAP.get(clean_text(r.get("status")).lower(), "") if r.get("status") else ""
        final_status = row_status if (source == "zentao" and row_status and status == "active") else status
        keywords = re.sub(r"[;；、]+", ",", clean_text(r.get("keywords", "")))
        data = {
            "library_id": library_id, "title": title[:512],
            "precondition": clean_text(r.get("precondition", "")),
            "steps": parse_steps(r.get("steps", ""), r.get("expected", "")),
            "case_type": case_type if case_type in CASE_TYPES else "其他",
            "stage": parse_stage(r.get("stage", "")),
            "priority": parse_priority(r.get("priority")),
            "keywords": keywords[:512],
            "version": clean_text(r.get("version", ""))[:64],
            "requirement_ids": clean_text(r.get("requirement_ids", ""))[:512],
            "prd_doc": clean_text(r.get("prd_doc", ""))[:1024],
            "design_doc": clean_text(r.get("design_doc", ""))[:1024],
            "bug_ids": clean_text(r.get("bug_ids", ""))[:512],
            "status": final_status,
        }
        try:
            data.update(_classification(r))  # Missing scope columns must not erase classification.
        except ValueError as exc:
            result["errors"].append(f"第 {i} 行：{exc}")
            continue
        zid = re.sub(r"\D", "", r.get("zentao_id", "")) if source == "zentao" else ""
        existing = None
        previous = []
        notice = ""
        try:
            if dry_run:
                path = preview_cases.resolve(module_path)
                existing = preview_cases.lookup(path, zid, data)
            elif zid:
                existing = db.query(TestCase).filter_by(library_id=library_id, zentao_id=zid).with_for_update().first()
            if zid and existing:
                if existing.projects and "projects" in data and set(existing.projects) != set(data["projects"]):
                    raise ValueError(f"禅道用例 #{zid} 的适用项目不同，请先在用例库核对")
                data.setdefault("projects", existing.projects)
                data.setdefault("environments", existing.environments)
                previous = existing.steps
            _apply_overrides(data, r.get("expected_overrides", ""), previous)
            if dry_run:
                # Similarity compares incoming rules, not the result of a subsequent merge.
                incoming_steps = [dict(step) for step in data["steps"]]
            elif not existing or existing.source in ("import", "zentao"):
                data["module_id"] = ensure_path(db, library_id, module_path) if module_path else None
                if not zid:
                    candidates = db.query(TestCase).filter_by(
                        library_id=library_id, module_id=data["module_id"], title=data["title"],
                        version=data["version"], precondition=data["precondition"]).order_by(TestCase.id).with_for_update()
                    key = _identity(data["steps"], data.get("projects", []), data.get("environments", []))
                    existing = next((c for c in candidates if _identity(c.steps, c.projects, c.environments) == key), None)
            protected = existing and existing.source not in ("import", "zentao")
            if plan is not None and existing and existing.status == "deleted":
                raise ValueError("匹配已删除的用例，请先在操作日志中核对")
            if protected:
                notice = "已匹配手工或其他来源用例，导入时跳过，不会覆盖"
            elif not zid and existing and _merge_overrides(data["steps"], existing.steps):
                notice = "无编号用例按步骤合并定制预期，保留已有规则"
            if not protected:
                simulated_steps = _checked_step_files(existing, data["steps"])
        except (ValueError, HTTPException) as exc:
            reason = exc.detail if isinstance(exc, HTTPException) else str(exc)
            result["errors"].append(f"第 {i} 行：{reason}")
            continue
        action = "skipped" if protected else "updated" if existing else "created"
        if plan is not None:
            if dry_run:
                # A simulated in-file match has no prior revision to guard.
                target = (existing.id, existing.revision) if existing and existing.revision is not None else None
                plan[i] = (action, path, target)
                result[action] += 1
            else:
                expected, _, target = plan.get(i, (None, None, None))
                if expected != action or (target and (existing.id, existing.revision) != target):
                    raise HTTPException(409, "库内用例已变化，请重新分析后确认")
        if dry_run:
            if not protected:
                # Retain step links in memory for later rows, not in the public preview.
                preview_cases.remember(path, zid, dict(data, steps=simulated_steps), existing, source, i)
            issues = checker.check(i, dict(data, steps=incoming_steps, **dict(zip(
                ("product", "module_name", "menu_l1", "menu_l2"), split_hierarchy(path)))))
            if notice:
                issues.insert(0, notice)
            if issues:
                result["warnings"].append({"row": i, "issues": issues})
        if len(result["preview"]) < 20:
            item = {**data, "module_path": module_path}
            if plan is not None:
                item.update(action=action, row=i, module_path=plan[i][1])
            result["preview"].append(item)
        if dry_run:
            continue
        owner = clean_text(r.get("owner")) or user
        if existing:
            if existing.source in ("import", "zentao"):
                case_svc.update_case(db, existing, data, user, note="重新导入")
                # Autoflush is disabled. A later unnumbered row must see the new title/path.
                if zid:
                    db.flush()
                result["updated"] += 1
                created_ids.append(existing.id)
            else:
                result["skipped"] += 1
            continue
        preferred_id = None
        if zid and zid.isdigit() and not db.get(TestCase, int(zid)):
            preferred_id = int(zid)
        case = case_svc.create_case(db, data, owner, source=source, zentao_id=zid, case_id=preferred_id, changed_by=user)
        created_ids.append(case.id)
        result["created"] += 1
    if not dry_run:
        if plan is not None and sum(result[k] for k in ("created", "updated", "skipped")) != len(plan):
            raise HTTPException(409, "库内用例已变化，请重新分析后确认")
        from .audit import record
        record(db, actor or user, "导入用例", filename or f"用例库 #{library_id}",
               f"新增 {result['created']}，更新 {result['updated']}，跳过 {result['skipped']}，错误 {len(result['errors'])}")
        db.commit()
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text(
                "SELECT setval(pg_get_serial_sequence('test_cases', 'id'), "
                "COALESCE((SELECT MAX(id) FROM test_cases), 1), true)"
            ))
            db.commit()
        case_svc.sync_index(db, created_ids)
    return result


def numbered_steps(steps: list[dict]) -> Iterator[tuple[str, str, str]]:
    counters = [0, 0, 0]
    for s in steps:
        lvl = min(max(int(s.get("level") or 0), 0), 2)
        counters[lvl] += 1
        for k in range(lvl + 1, 3):
            counters[k] = 0
        if lvl > 0 and counters[0] == 0:
            counters[0] = 1
        if lvl == 2 and counters[1] == 0:
            counters[1] = 1
        num = ".".join(str(counters[k]) for k in range(lvl + 1))
        yield num, s.get("step", ""), s.get("expected", "")


def combined_steps(steps: list[dict]) -> tuple[str, str, str]:
    rows = list(numbered_steps(steps))
    return ("\n".join(n for n, _, _ in rows),
            "\n".join(f"{n}. {s}" for n, s, _ in rows),
            "\n".join(f"{n}. {e}" for n, _, e in rows))


def export_hierarchy(case: TestCase, path: str) -> tuple[str, str, str, str]:
    from .modules import split_hierarchy
    return split_hierarchy(path) if path else (case.product, case.module_name, case.menu_l1, case.menu_l2)


def excel_value(value):
    if isinstance(value, str):
        return ILLEGAL_CHARACTERS_RE.sub("", value)
    return value


def excel_cell(ws, value) -> Cell:
    """Keep literal text, including leading '=' and Excel error names, as strings."""
    cell = WriteOnlyCell(ws, value=excel_value(value))
    if isinstance(value, str):
        cell.data_type = "s"
    return cell


EXPORT_HEADER = ["用例编号", "产品", "模块", "一级菜单", "二级菜单", "所属模块", "用例名称", "前置条件", "步骤", "预期",
                 "关键字", "优先级", "用例类型", "适用阶段", "版本", "研发需求ID", "Prod文档", "研发设计文档",
                 "相关Bug", "用例状态", "来源", "由谁创建", "适用项目", "标签", "适用环境", "定制预期"]


def export_xlsx(db: Session, cases: list[TestCase]) -> bytes:
    from ..models import STATUSES
    paths = module_paths(db)
    wb = Workbook()
    ws = wb.active
    ws.title = "用例"
    ws.append(EXPORT_HEADER)
    for c in cases:
        mpath = paths.get(c.module_id, "")
        p0, p1, p2, p3 = export_hierarchy(c, mpath)
        _, s_txt, e_txt = combined_steps(c.steps or [])
        overrides = {number: step["expected_overrides"]
                     for step, (number, _, _) in zip(c.steps, numbered_steps(c.steps))
                     if step.get("expected_overrides")}
        rules = json.dumps(overrides, ensure_ascii=False, separators=(",", ":")) if overrides else ""
        if len(rules) > 32767:
            raise HTTPException(400, f"用例 #{c.id} 的定制预期超出 Excel 单元格上限，请缩短后重试")
        row = [c.id, p0, p1, p2, p3, mpath, c.title, c.precondition, s_txt, e_txt,
               c.keywords, c.priority, c.case_type, c.stage, c.version, c.requirement_ids,
               c.prd_doc, c.design_doc, c.bug_ids, STATUSES.get(c.status, c.status), c.source, c.owner,
               "，".join("标准通用" if p == scope.STANDARD else p for p in c.projects),
               "，".join(c.tags), "，".join(c.environments), rules]
        ws.append([excel_cell(ws, value) for value in row])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
