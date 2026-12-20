"""Excel / CSV 用例导入，兼容禅道导出格式与常见个人模板。"""
import csv
import html
import io
import re
from collections.abc import Iterator

from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import Cell, ILLEGAL_CHARACTERS_RE, WriteOnlyCell
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..models import CASE_TYPES, STAGES, TestCase
from . import cases as case_svc, case_steps, scope
from .modules import ensure_path, module_paths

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
    if s.isdigit():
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


def import_rows(db: Session, library_id: int, rows: list[dict], user: str,
                status: str = "active", source: str = "import", dry_run: bool = False,
                default_module: str = "", actor: str = "", filename: str = "") -> dict:
    result = {"total": len(rows), "created": 0, "updated": 0, "skipped": 0, "errors": [], "preview": []}
    from .advice import ImportCheck
    from .modules import split_hierarchy
    checker = ImportCheck(db, library_id) if dry_run else None
    result["warnings"] = []
    created_ids = []
    preview_projects = {}
    if source == "zentao" and dry_run:
        existing_scopes = db.query(TestCase.zentao_id, TestCase.projects).filter(
            TestCase.library_id == library_id, TestCase.zentao_id != "")
        preview_projects = {zid: projects for zid, projects in existing_scopes}
    for i, r in enumerate(rows, start=1):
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
        if zid:
            if dry_run:
                current = preview_projects.get(zid, [])
            else:
                existing = db.query(TestCase).filter_by(library_id=library_id, zentao_id=zid).with_for_update().first()
                current = existing.projects if existing else []
            if current and "projects" in data and set(current) != set(data["projects"]):
                result["errors"].append(f"第 {i} 行：禅道用例 #{zid} 的适用项目不同，请先在用例库核对")
                continue
            preview_projects[zid] = data.get("projects", current)
            if current:
                data.setdefault("projects", current)
        if dry_run:
            issues = checker.check(i, dict(data, **dict(zip(
                ("product", "module_name", "menu_l1", "menu_l2"), split_hierarchy(module_path)))))
            if issues:
                result["warnings"].append({"row": i, "issues": issues})
        if len(result["preview"]) < 20:
            result["preview"].append({**data, "module_path": module_path})
        if dry_run:
            continue
        data["module_id"] = ensure_path(db, library_id, module_path) if module_path else None
        owner = clean_text(r.get("owner")) or user
        if not zid:
            # Without a stable external ID, identical titles can represent different rules.
            candidates = db.query(TestCase).filter_by(
                library_id=library_id, module_id=data["module_id"], title=data["title"],
                version=data["version"], precondition=data["precondition"]).with_for_update()
            contents = [case_steps.content(s) for s in data["steps"]]
            existing = next((c for c in candidates if [case_steps.content(s) for s in c.steps] == contents
                             and set(c.projects) == set(data.get("projects", []))), None)
        if existing:
            if existing.source in ("import", "zentao"):
                case_svc.update_case(db, existing, data, user, note="重新导入")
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
                 "相关Bug", "用例状态", "来源", "由谁创建", "适用项目", "标签"]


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
        row = [c.id, p0, p1, p2, p3, mpath, c.title, c.precondition, s_txt, e_txt,
               c.keywords, c.priority, c.case_type, c.stage, c.version, c.requirement_ids,
               c.prd_doc, c.design_doc, c.bug_ids, STATUSES.get(c.status, c.status), c.source, c.owner,
               "，".join("标准通用" if p == scope.STANDARD else p for p in c.projects),
               "，".join(c.tags)]
        ws.append([excel_cell(ws, value) for value in row])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
