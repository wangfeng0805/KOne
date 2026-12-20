"""Customer Excel layouts format existing cases without changing their business content."""
from collections.abc import Iterator
from io import BytesIO
from itertools import islice
from typing import Annotated

from fastapi import HTTPException
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy.orm import Session

from ..models import SOURCES, STATUSES, TestCase
from ..schemas import SearchRequest
from . import importer, scope
from .modules import module_paths

FIELDS = {
    "id":"用例编号", "title":"用例名称", "priority":"优先级", "precondition":"前置条件",
    "step_no":"步骤序号", "step":"操作步骤", "expected":"预期结果", "fixed":"固定值",
    "product":"产品", "module_name":"模块", "menu_l1":"一级菜单", "menu_l2":"二级菜单",
    "module_path":"所属模块", "projects":"适用项目", "tags":"标签", "keywords":"关键字",
    "case_type":"用例类型", "stage":"适用阶段", "version":"版本", "requirement_ids":"研发需求 ID",
    "prd_doc":"PRD 文档", "design_doc":"研发设计文档", "bug_ids":"相关 Bug", "status":"用例状态",
    "source":"来源", "created_by":"创建人", "updated_by":"更新人", "created_at":"创建日期",
    "updated_at":"更新日期", "revision":"修订号",
}

Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80,
                                         pattern=r"^[^\x00-\x1f]+$")]


class Column(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str
    label: Label
    value: str = Field(default="", max_length=1024)

    @field_validator("key")
    @classmethod
    def known_key(cls, key: str) -> str:
        if key not in FIELDS:
            raise ValueError("无法导出该字段")
        return key


class Layout(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Label
    per_step: bool = False
    priorities: list[Label] = Field(default=["P1", "P2", "P3", "P4"], min_length=4, max_length=4)
    columns: list[Column] = Field(min_length=1, max_length=48)

    @field_validator("columns")
    @classmethod
    def distinct_names(cls, columns: list[Column]) -> list[Column]:
        if len({c.label for c in columns}) != len(columns):
            raise ValueError("导出列名不能重复")
        return columns


class SearchExport(SearchRequest):
    layout: Layout | None = None


PRESETS = [
    Layout(name="客户交付 · 中文", columns=[
        Column(key=k, label=FIELDS[k]) for k in
        ("id", "module_path", "title", "priority", "precondition", "step", "expected")
    ]),
    Layout(name="UAT · English", per_step=True, priorities=["Critical", "High", "Medium", "Low"],
           columns=[Column(key=k, label=label) for k, label in [
               ("id", "Case ID"), ("title", "Test case"), ("priority", "Priority"),
               ("precondition", "Prerequisites"), ("step_no", "Step"), ("step", "Action"),
               ("expected", "Expected result"),
           ]] + [Column(key="fixed", label="Stage", value="UAT")]),
]


def _case_rows(c: TestCase, path: str, layout: Layout) -> Iterator[list]:
    product, module, first, second = importer.export_hierarchy(c, path)
    values = {
        "id": c.id, "title": c.title, "precondition": c.precondition,
        "priority": layout.priorities[c.priority - 1] if 1 <= c.priority <= 4 else c.priority,
        "product": product, "module_name": module, "menu_l1": first, "menu_l2": second,
        "module_path": path, "projects": "，".join("标准通用" if p == scope.STANDARD else p for p in c.projects),
        "tags": "，".join(c.tags), "keywords": c.keywords, "case_type": c.case_type, "stage": c.stage,
        "version": c.version, "requirement_ids": c.requirement_ids, "prd_doc": c.prd_doc,
        "design_doc": c.design_doc, "bug_ids": c.bug_ids, "status": STATUSES.get(c.status, c.status),
        "source": SOURCES.get(c.source, c.source), "created_by": c.owner, "updated_by": c.updated_by,
        "created_at": c.created_at.strftime("%Y-%m-%d %H:%M"),
        "updated_at": c.revised_at.strftime("%Y-%m-%d %H:%M"), "revision": c.revision,
    }
    steps = (importer.numbered_steps(c.steps) if layout.per_step and c.steps
             else [importer.combined_steps(c.steps or [])])
    for number, action, expected in steps:
        values.update(step_no=number, step=action, expected=expected)
        row = [importer.excel_value(col.value if col.key == "fixed" else values[col.key]) for col in layout.columns]
        if any(isinstance(v, str) and len(v) > 32767 for v in row):
            raise HTTPException(400, f"用例 #{c.id} 超出 Excel 单元格字数上限，请按步骤分行或缩短内容")
        yield row


def render(db: Session, cases: list[TestCase], layout: Layout, preview: bool) -> dict | bytes:
    if not cases:
        raise HTTPException(400, "当前范围没有可导出的用例")
    paths = module_paths(db)
    headers = [col.label for col in layout.columns]
    count = sum(max(1, len(c.steps or [])) for c in cases) if layout.per_step else len(cases)
    if count >= 1048576:
        raise HTTPException(400, "超出 Excel 单表行数上限，请缩小导出范围")
    rows = (row for c in cases for row in _case_rows(c, paths.get(c.module_id, ""), layout))
    if preview:
        return dict(headers=headers, case_count=len(cases), row_count=count, rows=list(islice(rows, 10)))

    wb = Workbook(write_only=True)
    ws = wb.create_sheet("用例")
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{count + 1}"
    for i, column in enumerate(layout.columns, start=1):
        width = 44 if column.key in ("title", "precondition", "step", "expected", "module_path") else 20
        ws.column_dimensions[get_column_letter(i)].width = width
    font = Font(bold=True, color="FFFFFF")
    fill = PatternFill("solid", fgColor="234E94")
    align = Alignment(vertical="top", wrap_text=True)
    cells = [importer.excel_cell(ws, header) for header in headers]
    for cell in cells:
        cell.font, cell.fill, cell.alignment = font, fill, align
    ws.append(cells)
    output = BytesIO()
    try:
        for row in rows:
            cells = [importer.excel_cell(ws, value) for value in row]
            for cell in cells:
                cell.alignment = align
            ws.append(cells)
    finally:
        wb.save(output)
    return output.getvalue()
