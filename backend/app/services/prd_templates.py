"""Shared PRD templates. Rendering returns editable Markdown, never writes existing documents."""
from datetime import datetime, timezone
import re
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from ..models.knowledge import PrdTemplateSettings
from .audit import record


HEADER = {
    "id": "header-202701", "name": "202701抬头样式", "builtin": True,
    "body": """# {{文档标题}}

| 文档信息 | | | |
| --- | --- | --- | --- |
| 产品名称： | {{产品}}{{版本}} | 文档版本号： | {{文档版本}} |
| 产品负责： | {{创建人}} | 文档创建日期： | {{创建日期}} |
| 产品评审通过日期： | | 技术评审通过日期： | |
| 禅道迭代链接 | | | |
| 设计链接 | | | |
| 参考交互链接 | | | |

| 修订信息 | | | | |
| --- | --- | --- | --- | --- |
| 版本编号 | 时间 | 修改者 | 修订内容 | 备注 |
| {{文档版本}} | {{创建日期}} | {{创建人}} | 文档创建 | |
| | | | | |
| | | | | |

""",
}


class Template(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    name: str = Field(min_length=1, max_length=64)
    body: str = Field(min_length=1, max_length=50000)


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0)
    default_id: str = Field(max_length=64)
    items: list[Template] = Field(max_length=50)


def catalog(db):
    row = db.get(PrdTemplateSettings, 1)
    return {"revision": row.revision if row else 0, "default_id": row.default_id if row else HEADER["id"],
            "items": [HEADER, *(row.items if row else [])]}


def save(db, body, actor):
    ids, names = {HEADER["id"]}, {HEADER["name"].casefold()}
    for item in body.items:
        if item.id in ids or item.name.casefold() in names:
            raise HTTPException(422, "模板名称或编号重复")
        if "\x00" in item.name + item.body or "/api/enterprise/features/" in item.body:
            raise HTTPException(422, "模板不能包含无效字符或文档专属资源地址")
        ids.add(item.id)
        names.add(item.name.casefold())
    if body.default_id and body.default_id not in ids:
        raise HTTPException(422, "请重新选择默认模板")
    row = db.get(PrdTemplateSettings, 1)
    conflict = "模板设置已更新，请重新打开模板管理后再修改"
    if (row.revision if row else 0) != body.revision:
        raise HTTPException(409, conflict)
    if not row:
        row = PrdTemplateSettings(id=1)
        db.add(row)
    row.default_id = body.default_id
    row.items = [item.model_dump() for item in body.items]
    record(db, actor, "设置 PRD 模板", "系统模板", f"自定义模板 {len(row.items)} 篇，默认 {body.default_id or '空白'}")
    try:
        db.commit()
    except (IntegrityError, StaleDataError) as exc:
        db.rollback()
        raise HTTPException(409, conflict) from exc
    return catalog(db)


def render(db, fields, author, created_at=None):
    settings = catalog(db)
    selected = settings["default_id"] if fields.template_id is None else fields.template_id
    if not selected:
        return ""
    template = next((t for t in settings["items"] if t["id"] == selected), None)
    if not template:
        raise HTTPException(422, "模板已移除，请重新选择")
    stamp = created_at or datetime.now(timezone.utc)
    if not stamp.tzinfo:
        stamp = stamp.replace(tzinfo=timezone.utc)
    values = {"文档标题": fields.name, "产品": fields.product, "模块": fields.module_name,
              "项目": fields.project, "版本": fields.version, "文档版本": fields.version.strip() or "1.0",
              "创建人": author.display_name or author.username,
              "创建日期": stamp.astimezone(ZoneInfo("Asia/Shanghai")).date().isoformat()}

    def substitute(match):
        value = values.get(match[1])
        if value is None:
            return match[0]
        return re.sub(r"([\\|`*_\[\]<>~])", r"\\\1", " ".join(value.split()))

    text = re.sub(r"{{([^{}\n]+)}}", substitute, template["body"])
    if len(text) > 300000:
        raise HTTPException(422, "模板填充后超过 30 万字，请缩短模板")
    return text
