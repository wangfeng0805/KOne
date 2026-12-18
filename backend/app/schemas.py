from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Step(BaseModel):
    step: str = ""
    expected: str = ""
    level: int = 0


class CaseBase(BaseModel):
    library_id: int = 1
    module_id: int | None = None
    product: str = ""
    module_name: str = ""
    menu_l1: str = ""
    menu_l2: str = ""
    title: str = Field(min_length=1, max_length=512)
    precondition: str = ""
    steps: list[Step] = []
    case_type: str = "功能测试"
    stage: str = ""
    priority: int = Field(3, ge=1, le=4)
    keywords: str = ""
    version: str = ""
    requirement_ids: str = ""
    prd_doc: str = ""
    design_doc: str = ""
    bug_ids: str = ""
    status: str = "active"

    @field_validator("steps")
    @classmethod
    def _drop_empty(cls, v: list[Step]):
        return [s for s in v if s.step.strip() or s.expected.strip()]


class CaseCreate(CaseBase):
    source: str = "manual"
    attachment_ids: list[int] = []


class CaseUpdate(CaseBase):
    note: str = ""
    attachment_ids: list[int] | None = None


class AttachmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    kind: str = "attachment"
    filename: str
    mime: str
    size: int
    caption: str


class CaseOut(CaseBase):
    model_config = ConfigDict(from_attributes=True)
    id: int
    module_path: str = ""
    source: str
    zentao_id: str
    owner: str
    reviewer: str
    revision: int
    created_at: datetime | None
    updated_at: datetime | None
    attachments: list[AttachmentOut] = []


class BatchUpdate(BaseModel):
    ids: list[int]
    module_id: int | None = None
    product: str | None = None
    module_name: str | None = None
    menu_l1: str | None = None
    menu_l2: str | None = None
    priority: int | None = Field(None, ge=1, le=4)
    status: str | None = None
    version: str | None = None
    stage: str | None = None
    requirement_ids: str | None = None


class SearchFilters(BaseModel):
    library_id: int | None = 1
    module_id: int | None = None
    case_type: str | None = None
    stage: str | None = None
    source: str | None = None
    priority: list[int] | None = None
    status: list[str] | None = ["active", "draft", "investigate"]
    version: str | None = None
    requirement_ids: str | None = None


class SearchRequest(BaseModel):
    query: str
    mode: str = Field("fuzzy", pattern="^(fuzzy|exact)$")
    filters: SearchFilters = SearchFilters()
    top_k: int = Field(100, ge=1, le=500)


class SimilarRequest(BaseModel):
    library_id: int | None = 1
    title: str
    precondition: str = ""
    steps: list[Step] = []
    exclude_id: int | None = None


class ModuleIn(BaseModel):
    library_id: int = 1
    parent_id: int | None = None
    name: str = Field(min_length=1, max_length=128)
    sort: int = 0


class ModuleUpdate(BaseModel):
    name: str | None = None
    parent_id: int | None = None
    sort: int | None = None


class LibraryIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str = ""


class LoginIn(BaseModel):
    username: str
    password: str


class UserIn(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    display_name: str = ""
    password: str = Field(min_length=6)
    role: str = "member"


class ChatRequest(BaseModel):
    job_id: str | None = None
    new_job: bool = False
    message: str = Field(default="", max_length=30000)
    session_id: str = "default"
    library_id: int | None = 1
    module_id: int | None = None
    attachment_ids: list[int] = []
    card_action: dict | None = None  # 小梦 V2 风格结构化卡片回调


class DraftAccept(BaseModel):
    job_id: str | None = None
    library_id: int = 1
    drafts: list[dict]
    attachment_ids: list[int] = []  # 关联到新入库用例的 PRD/设计文档/UI图
