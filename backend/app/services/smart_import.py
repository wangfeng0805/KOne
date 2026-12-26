"""Local, read-only spreadsheet analysis before the shared case importer writes anything."""
import csv
import hashlib
import hmac
import io
import json
import re
import unicodedata
from collections import defaultdict
from zipfile import ZipFile

from fastapi import HTTPException
from openpyxl import load_workbook

from ..config import settings
from ..models import Library
from . import importer
from .modules import module_paths, path_parts


# Keep aliases specific to this opt-in path. Historical uploads keep their original mappings.
_EXTRA = {
    "zentao_id": ["禅道用例编号", "禅道编号", "禅道ID", "禅道用例ID", "Case ID", "Test Case ID", "ZenTao ID"],
    "title": ["用例", "测试用例", "测试用例名称", "测试用例标题", "测试场景", "用例描述",
              "Case Name", "Test Case", "Test Case Name", "Test Case Title", "Case Title", "Scenario", "Title"],
    "module": ["目录", "功能点", "业务模块", "Module", "Module Path", "Feature"],
    "product": ["产品名称", "Product Name"], "module_name": ["模块名称"],
    "steps": ["操作", "执行步骤", "测试操作", "操作流程", "测试过程", "Test Steps", "Actions", "Action", "Step"],
    "precondition": ["前置", "准备条件", "前置步骤", "Preconditions", "Setup", "Prerequisites"],
    "expected": ["期望", "预期输出", "预期效果", "预期表现", "预期值", "预期返回", "断言", "验证点",
                 "Expected Result", "Expected Results", "Expected Outcome", "Expected Output"],
    "priority": ["优先度", "Priority Level"], "case_type": ["Type", "Test Type"],
    "version": ["Version No"], "projects": ["Project"], "environments": ["Environment"],
    "requirement_ids": ["Requirement ID", "Story ID", "关联需求", "关联需求ID"], "keywords": ["Keyword"],
    "prd_doc": ["PRD", "PROD"], "design_doc": ["Design Document", "技术方案"],
}
_LABELS = {key: names[0] for key, names in importer.ALIASES.items()}
_LABELS.update(title="用例名称", module="所属模块", zentao_id="禅道用例编号", prd_doc="PRD 文档")
_EMPTY = "未找到可读取的用例，请检查表头下方是否有数据"
_STALE = "文件、选项或库内用例已变化，请重新分析后确认"


def _norm(text):
    text = unicodedata.normalize("NFKC", text).lower()
    text = re.sub(r"\((?:必填|选填|required|optional)\)", "", text)
    return re.sub(r"[\s_*:：\-]+", "", text)


_KEYS = {_norm(alias): key for key, names in importer.ALIASES.items()
         for alias in [key, *names, *_EXTRA.get(key, ())]}


def identify_header(name: str) -> str | None:
    """Recognize a case column by its visible label, without reading any file."""
    return _KEYS.get(_norm(name))


def _quality(row):
    keys = {identify_header(value) for value in row} - {None}
    return len(keys) + len(keys & {"title", "steps", "expected"})


def _rows(values, *, sample=False):
    rows = []
    cells = 0
    for line in values:
        cells += len(line)
        if len(rows) >= 50000 or len(line) > 512 or cells > 1_000_000:
            raise HTTPException(422, "工作表过大，请拆成每份不超过 5 万行、512 列、100 万个单元格的文件")
        cells_text = ["" if value is None else str(value).strip() for value in line]
        while cells_text and not cells_text[-1]:
            cells_text.pop()
        rows.append(cells_text)
        if sample and len(rows) == 20:
            break
    return rows


def _csv(content):
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = content.decode("utf-16")
    else:
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = content.decode("gb18030")
    if "\0" in text:
        raise ValueError("invalid CSV")
    # Description lines before the header make csv.Sniffer unreliable.
    def score(separator):
        sample = _rows(csv.reader(io.StringIO(text), delimiter=separator), sample=True)
        return max(((_quality(row), min(len(row), 2)) for row in sample), default=(0, 0))
    delimiter = max(",\t;", key=score)
    return _rows(csv.reader(io.StringIO(text), delimiter=delimiter, strict=True))


def _table(filename, content, sheet, ask):
    if not filename.lower().endswith((".csv", ".xlsx")):
        raise HTTPException(422, "请选择 .xlsx 或 .csv 文件，旧版表格请另存为 .xlsx")
    try:
        if filename.lower().endswith(".csv"):
            return [], "", _csv(content)
        with ZipFile(io.BytesIO(content)) as archive:
            if sum(part.file_size for part in archive.infolist()) > 100 * 1024**2:
                raise HTTPException(422, "工作簿解压后超过 100 MB，请拆分后上传")
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True, keep_links=False)
        try:
            visible = {ws.title: ws for ws in wb.worksheets if ws.sheet_state == "visible"}
            if not visible:
                raise HTTPException(422, "没有可见的工作表")
            if sheet and sheet not in visible:
                raise HTTPException(422, "工作表已变化，请重新选择")
            if not sheet and len(visible) > 1:
                scores = {}
                for name, ws in visible.items():
                    sample = _rows(ws.values, sample=True)
                    scores[name] = max(map(_quality, sample), default=0)
                sheet = max(scores, key=scores.get)
                if sum(score >= 3 for score in scores.values()) != 1:
                    ask("sheet", "找到多张工作表，这次导入哪一张？")
            sheet = sheet or next(iter(visible))
            return list(visible), sheet, _rows(visible[sheet].values)
        finally:
            wb.close()
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(422, "无法读取表格，请检查文件格式、编码或密码保护，另存为 .xlsx 或 UTF-8 CSV 后再试") from None


def _mapping(headers, columns, ask):
    try:
        manual = json.loads(columns)
    except (ValueError, RecursionError):
        raise HTTPException(422, "列选择无效，请重新分析") from None
    if not isinstance(manual, dict) or any(
        key not in _LABELS or type(value) is not int or not -1 <= value < len(headers)
        for key, value in manual.items()
    ):
        raise HTTPException(422, "列选择无效，请重新选择")
    selected = {key: i for key, i in manual.items() if i >= 0}
    taken = set(selected.values())
    if len(taken) != len(selected):
        raise HTTPException(422, "同一列不能分配给多个字段")
    keys = [identify_header(header) for header in headers]
    # In a native export 模块 is a level and 所属模块 already contains the entire path.
    if "所属模块" in headers and "模块" in headers:
        keys[headers.index("模块")] = "module_name"
    candidates = defaultdict(list)
    for i, key in enumerate(keys):
        if key and key not in manual and i not in taken:
            candidates[key].append(i)
    for key, indices in candidates.items():
        if len(indices) > 1:
            ask(key, f"有多列像「{_LABELS[key]}」，使用哪一列？")
        else:
            selected[key] = indices[0]
    if "title" not in selected and len(candidates["title"]) < 2:
        ask("title", "哪一列是用例名称？")
    for key in ("steps", "expected"):
        if key not in manual and not candidates[key] and key not in selected:
            ask(key, f"未识别到「{_LABELS[key]}」，请选择一列或忽略")
    return selected


def _source(filename, headers, rows, source, notes, ask):
    numbers = [row["zentao_id"] for row in rows if row.get("zentao_id")]
    # Do not strip letters or punctuation from local case numbers such as TC-42.
    bad = [r for r in rows if r.get("zentao_id") and not re.fullmatch(r"#?[1-9][0-9]{0,8}", r["zentao_id"])]
    if bad:
        for r in bad:
            r.pop("zentao_id")
        notes.append(f"{len(bad)} 行编号不是可用的禅道数字编号，这些行按内容匹配。")
    if source != "auto":
        return source, "已按你的选择使用禅道编号匹配" if source == "zentao" else "已按你的选择使用用例内容匹配"
    if not numbers or len(numbers) == len(bad):
        return "import", "没有可用的禅道编号，按用例内容匹配"
    explicit = any(re.search("禅道|zentao", name, re.I) for name in [filename, *headers])
    zen_module = any(re.search(r"\(#\d+\)", row.get("module", "")) for row in rows)
    if not bad and (explicit or zen_module):
        return "zentao", "识别到禅道标记和数字编号，优先按禅道编号匹配"
    if {"所属模块", "来源", "定制预期"} <= set(headers):
        return "import", "识别到本系统导出的用例，按内容匹配"
    ask("source", "表里有数字编号，是否来自禅道？")
    return "import", "普通序号可能与禅道编号相同，请确认匹配方式"


def module_label(row):
    """Carry explicit product/menu levels through both spreadsheets and document conversion."""
    product = row.get("product", "").strip("/")
    menus = [row.get(key, "").strip("/") for key in ("menu_l1", "menu_l2")]
    module = row.get("module_name") or row.get("module", "")
    if not product and not any(menus):
        return module
    middle = [part.strip() for part in re.split(r"[/>＞]", module) if part.strip()]
    if product and middle[:1] != [product]:
        middle.insert(0, product)
    leaf = [name for name in menus if name]
    if leaf and middle[-len(leaf):] != leaf:
        middle.extend(leaf)
    return "/" + "/".join(middle)


def _prepare_modules(db, library_id, rows, module_id, ask):
    paths = module_paths(db, library_id)
    if module_id not in (None, 0) and module_id not in paths:
        raise HTTPException(422, "所选模块不属于当前用例库，请重新选择")
    fallback = paths.get(module_id, "")
    leaves = defaultdict(list)
    for path in paths.values():
        leaves[path.rsplit("/", 1)[-1]].append(path)
    missing = 0
    for r in rows:
        full = module_label(r)
        for key in ("product", "module_name", "menu_l1", "menu_l2"):
            r.pop(key, None)
        try:
            levels, short = path_parts(full)
        except HTTPException:
            r["module"] = full  # importer reports the exact sheet row
            continue
        if short and len(leaves[levels[0]]) == 1:
            full = leaves[levels[0]][0]
        elif not levels or (short and len(leaves[levels[0]]) > 1):
            if r.get("title"):
                missing += 1
            full = fallback
        else:
            full = "/" + "/".join(levels)
        r["module"] = full
    if missing and module_id is None:
        ask("module_id", f"{missing} 条用例未注明模块或模块重名，放在哪里？")
    return missing, set(paths.values())


def _summarize(rows, known_paths, plan, status):
    notes = []
    destinations = sorted({path for action, path, _ in plan.values()
                           if action != "skipped" and path and path not in known_paths})
    if destinations:
        names = "、".join(destinations[:3])
        notes.append(f"将按表格创建 {len(destinations)} 个新的归属目录，包括 {names}。")
    gaps = []
    for key, label in (("steps", "步骤"), ("expected", "预期")):
        missing = sum(1 for row in rows if row["_line"] in plan
                      and plan[row["_line"]][0] != "skipped" and not row.get(key))
        if missing:
            gaps.append(f"{missing} 条缺少{label}")
    if gaps:
        hint = "请在评审前补全。" if status == "draft" else "建议先在「导入设置」选为草稿，补全后再评审。"
        notes.append("，".join(gaps) + "。" + hint)
    return notes


def analyze_import(db, user, library_id, filename, content, source, status, sheet, columns, module_id, dry_run, token):
    if source not in ("auto", "import", "zentao") or status not in ("active", "draft"):
        raise HTTPException(422, "请核对匹配方式和入库状态")
    # Serialize confirmed imports per library before looking up any matching cases.
    if not db.get(Library, library_id, with_for_update=not dry_run):
        raise HTTPException(422, "所选用例库已不存在")
    questions, notes = [], []

    def ask(key, label):
        questions.append({"key": key, "label": label})

    sheets, sheet, values = _table(filename, content, sheet, ask)
    # Prefer an actual header to a one-cell report title above it.
    start = max(range(min(20, len(values))),
                key=lambda n: (_quality(values[n]), min(2, len(values[n]))), default=0)
    if not values or not values[start] or not any(values[start + 1:]):
        if len(sheets) < 2:
            raise HTTPException(422, _EMPTY)
        questions.clear()
        ask("sheet", "这张表没有用例数据，请选择另一张工作表")
        values, start = [[]], 0
    headers = values[start]
    mapping = _mapping(headers, columns, ask)
    rows = []
    for index, cells in enumerate(values[start + 1:], start + 2):
        if not cells:
            continue
        row = {key: cells[i] for key, i in mapping.items() if i < len(cells) and cells[i]}
        row["_line"] = index
        rows.append(row)
    detected, reason = _source(filename, headers, rows, source, notes, ask)
    missing, known_paths = _prepare_modules(db, library_id, rows, module_id, ask)
    kwargs = dict(source=detected, status=status, actor=user.username, filename=filename, plan={})
    owner = user.display_name or user.username
    # A dry run never resolves paths by creating module records. Replay it at confirmation
    # to catch changed match targets, including revisions of rows beyond the first 20.
    if questions:
        if questions[0]["key"] == "sheet":
            # Other choices depend on the selected sheet. Never ask about the wrong one.
            questions = questions[:1]
        result = dict(total=len(rows), created=0, updated=0, skipped=0, errors=[], preview=[], warnings=[])
    else:
        result = importer.import_rows(db, library_id, rows, owner, dry_run=True, **kwargs)
        notes.extend(_summarize(rows, known_paths, kwargs["plan"], status))
    ready = not questions and bool(result["created"] + result["updated"])
    signature = ""
    if ready:
        payload = [user.id, library_id, filename, hashlib.sha256(content).hexdigest(), detected,
                   status, sheet, mapping, module_id, kwargs["plan"], result["errors"], notes]
        signature = hmac.new(settings.JWT_SECRET.encode(), json.dumps(payload, sort_keys=True).encode(),
                             hashlib.sha256).hexdigest()
    if not dry_run:
        if not ready or not token.isascii() or not hmac.compare_digest(token, signature):
            raise HTTPException(409, _STALE)
        result = importer.import_rows(db, library_id, rows, owner, dry_run=False, **kwargs)
        notes.clear()
    result["analysis"] = dict(
        source=detected, reason=reason, sheets=sheets, sheet=sheet, headers=headers, header_row=start + 1,
        columns=mapping, fields=[dict(key=key, label=label) for key, label in _LABELS.items()],
        missing_module=missing, questions=questions, ready=ready and dry_run,
        token=signature if dry_run else "", notes=notes,
    )
    return result
