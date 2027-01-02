from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator, model_validator

from .services.scope import normalize
from .services.work_skills import SkillIds
from .services.expectations import normalize_rule, normalize_environments

Projects = Annotated[list[str], AfterValidator(lambda v: normalize(v, projects=True))]
Tags = Annotated[list[str], AfterValidator(normalize)]


Environments = Annotated[list[str], AfterValidator(normalize_environments)]


class ExpectedOverride(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    customer: str = Field("", max_length=96)
    project: str = Field("", max_length=96)
    environment: str = Field("", max_length=96)
    expected: str = Field(min_length=1, max_length=4000)

    @model_validator(mode="after")
    def validate_scope(self):
        self.customer, self.project, self.environment = normalize_rule(
            self.customer, self.project, self.environment)
        return self


class Step(BaseModel):
    expected_overrides: list[ExpectedOverride] | None = Field(None, max_length=64)
    step: str = ""
    expected: str = ""
    level: int = 0
    step_id: str = Field(default="", max_length=64, pattern=r"^[A-Za-z0-9_-]*$")
    attachment_ids: list[Annotated[int, Field(gt=0)]] | None = Field(default=None, max_length=100)


class ExpectationPreview(BaseModel):
    customer: str = Field("", max_length=96)
    project: str = Field("", max_length=128)
    environment: str = Field("", max_length=96)
    projects: Projects = []
    environments: Environments = []
    steps: list[Step]


class CaseBase(BaseModel):
    environments: Environments = []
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
    projects: Projects = []
    tags: Tags = []
    version: str = ""
    requirement_ids: str = ""
    prd_doc: str = ""
    design_doc: str = ""
    bug_ids: str = ""
    status: str = "active"

    @field_validator("steps")
    @classmethod
    def _drop_empty(cls, v: list[Step]):
        if any(s.expected_overrides and not s.step.strip() for s in v):
            raise ValueError("请为定制预期填写操作步骤")
        if any(s.attachment_ids and not s.step.strip() for s in v):
            raise ValueError("请为带有附件的步骤填写操作内容")
        return [s for s in v if s.step.strip() or s.expected.strip()]


class CaseCreate(CaseBase):
    source: str = "manual"
    attachment_ids: list[int] = []


class RestoreRequest(BaseModel):
    revision: int = Field(ge=1)
    expected_revision: int = Field(ge=1)


class CaseUpdate(CaseBase):
    expected_revision: int | None = Field(None, ge=1)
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
    expected_module_path: str | None = None
    expected_revisions: dict[int, int] | None = None
    projects: Projects | None = None
    add_tags: Tags | None = None
    remove_tags: Tags | None = None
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


class CaseActivityFilters(BaseModel):
    environment: str = Field("", max_length=96)
    step_gap: Literal["incomplete", "no_steps", "no_action", "no_expected", "some_expected"] | None = None
    created_by: str = ""
    updated_by: str = ""
    created_from: date | None = None
    created_to: date | None = None
    updated_from: date | None = None
    updated_to: date | None = None


class SearchFilters(CaseActivityFilters):
    project: str = ""
    customer: str = ""
    tags: Tags = []
    library_id: int | None = 1
    module_id: int | None = None
    case_type: str | None = None
    stage: str | None = None
    source: str | None = None
    priority: list[int] | None = None
    status: list[str] | None = ["active", "draft", "investigate"]
    version: str | None = None
    requirement_ids: str | None = None


class SearchRule(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    field: Literal["id","zentao_id","title","projects","tags","product","module_name","menu_l1","menu_l2",
                   "keywords","precondition","step","expected","version","case_type",
                   "requirement_ids","priority","caption","bug_ids","prd_doc","design_doc"]
    op: Literal["contains","not_contains","eq","ne"]
    value: str = Field(min_length=1, max_length=512)


class SearchRequest(BaseModel):
    query: str = Field("", max_length=4000)
    mode: Literal["fuzzy","exact","advanced"] = "fuzzy"
    filters: SearchFilters = SearchFilters()
    top_k: int = Field(100, ge=1, le=500)
    offset: int = Field(0, ge=0)
    rules: list[SearchRule] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def validate_search(self):
        if (self.mode == "advanced") != bool(self.rules):
            raise ValueError("高级搜索需填写至少一个条件，其他模式不接受字段条件")
        if self.mode == "exact" and len(self.query.split()) > 20:
            raise ValueError("关键词最多 20 个")
        return self


class SimilarRequest(BaseModel):
    environments: Environments = []
    projects: Projects = []
    product: str = ""
    module_name: str = ""
    version: str = ""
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


from .ai_platform.registry import validate_jobs


class UserIn(BaseModel):
    jobs: Annotated[list[str], AfterValidator(validate_jobs)]
    username: str = Field(min_length=2, max_length=64)
    display_name: str = Field(default="",max_length=128)
    password: str = Field(min_length=6,max_length=256)
    role: Literal["member", "admin"] = "member"

    @field_validator("username")
    @classmethod
    def clean_username(cls, name):
        if len(name.strip()) < 2:
            raise ValueError("用户名至少两个字符")
        return name.strip()


DesignSources = Annotated[list[Literal["knowledge", "no_database"]], Field(max_length=2),
                          AfterValidator(lambda items: list(dict.fromkeys(items)))]


class ChatRequest(BaseModel):
    skill_ids: SkillIds = Field(default_factory=list)
    design_sources: DesignSources | None = None
    project: str = Field(default="", max_length=96)
    job_id: str | None = None
    new_job: bool = False
    message: str = Field(default="", max_length=30000)
    session_id: str = "default"
    library_id: int | None = 1
    module_id: int | None = None
    attachment_ids: list[int] = []
    card_action: dict | None = None  # 小梦 V2 风格结构化卡片回调


class DraftAccept(BaseModel):
    # Human decisions travel separately. Never infer approval from a generated draft.
    assertion_reviews: dict[str, dict[str, dict]] = Field(default_factory=dict)
    job_id: str | None = None
    library_id: int = 1
    drafts: list[dict]
    attachment_ids: list[int] = []  # 关联到新入库用例的 PRD/设计文档/UI图
