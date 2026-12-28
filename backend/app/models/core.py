"""核心业务数据模型：用例库、目录、用例、历史、附件、生成任务、反馈与审计。"""
from datetime import datetime

from sqlalchemy import (JSON, Boolean, DateTime, ForeignKey, Integer, LargeBinary, String, Text,
                        UniqueConstraint, case, func, select)
from sqlalchemy.orm import Mapped, column_property, mapped_column, relationship

from ..db import Base

CASE_TYPES = ["单元测试", "接口测试", "功能测试", "安装部署", "配置相关", "性能测试", "安全相关", "其他"]
STAGES = ["单元测试阶段", "功能测试阶段", "集成测试阶段", "系统测试阶段", "冒烟测试阶段", "版本验证阶段"]
STATUSES = {"active": "正常", "draft": "草稿", "investigate": "研究中", "deprecated": "已废弃"}
SOURCES = {"manual": "手工", "ai": "AI生成", "import": "Excel导入", "zentao": "禅道迁移"}


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    display_name: Mapped[str] = mapped_column(String(64), default="")
    password_hash: Mapped[str] = mapped_column(String(256))
    role: Mapped[str] = mapped_column(String(16), default="member")  # admin / member
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class SupportTicket(Base):
    """账号菜单的意见反馈，与 AI 用例采纳统计分开保存。"""
    __tablename__ = "support_tickets"
    id: Mapped[int] = mapped_column(primary_key=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    author: Mapped[User] = relationship(foreign_keys=[author_id])
    content: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="processing", index=True)
    reply: Mapped[str] = mapped_column(Text, default="")
    handler_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    handler: Mapped[User | None] = relationship(foreign_keys=[handler_id])
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    images: Mapped[list["SupportImage"]] = relationship(order_by="SupportImage.id", cascade="all, delete-orphan")


class PendingImageDelete(Base):
    """Retain failed cleanup work independently of the deleted image and its parent."""
    __tablename__ = "pending_image_deletes"
    object_key: Mapped[str] = mapped_column(String(255), primary_key=True)
    store_id: Mapped[str] = mapped_column(String(64), index=True)


class SupportImage(Base):
    __tablename__ = "support_images"
    id: Mapped[int] = mapped_column(primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("support_tickets.id", ondelete="CASCADE"), index=True)
    media_type: Mapped[str] = mapped_column(String(32))
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    object_key: Mapped[str | None] = mapped_column(String(255))


class CaseExportTemplate(Base):
    """A QA user's reusable column layout, independent of cases and search filters."""
    __tablename__ = "case_export_templates"
    __table_args__ = (UniqueConstraint("user_id", "name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(80))
    layout: Mapped[dict] = mapped_column(JSON)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    __mapper_args__ = {"version_id_col": revision}


class Library(Base):
    """用例库 / 产品，例如「测试组标准产品测试用例库」。"""
    __tablename__ = "libraries"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    sort: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Module(Base):
    __tablename__ = "modules"
    __table_args__ = (UniqueConstraint("library_id", "parent_id", "name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int] = mapped_column(ForeignKey("libraries.id", ondelete="CASCADE"), index=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("modules.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(128))
    sort: Mapped[int] = mapped_column(Integer, default=0)


class TestCase(Base):
    __test__ = False
    __tablename__ = "test_cases"
    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int] = mapped_column(ForeignKey("libraries.id", ondelete="CASCADE"), index=True)
    module_id: Mapped[int | None] = mapped_column(ForeignKey("modules.id", ondelete="SET NULL"), index=True)

    # 1. 产品-模块-一级菜单-二级菜单（与模块树双向同步）
    product: Mapped[str] = mapped_column(String(128), default="", index=True)
    module_name: Mapped[str] = mapped_column(String(128), default="")
    menu_l1: Mapped[str] = mapped_column(String(128), default="")
    menu_l2: Mapped[str] = mapped_column(String(128), default="")

    title: Mapped[str] = mapped_column(String(512))
    precondition: Mapped[str] = mapped_column(Text, default="")
    # step_id 和 attachment_ids 随步骤及历史修订保存，level=1 表示上一条的子级步骤
    steps: Mapped[list] = mapped_column(JSON, default=list)
    case_type: Mapped[str] = mapped_column(String(32), default="功能测试")
    stage: Mapped[str] = mapped_column(String(256), default="")        # 多个阶段用逗号分隔
    priority: Mapped[int] = mapped_column(Integer, default=3)          # 1 最高 – 4 最低
    keywords: Mapped[str] = mapped_column(String(512), default="")
    version: Mapped[str] = mapped_column(String(64), default="")

    environments: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")
    projects: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")
    tags: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")

    # 追溯
    requirement_ids: Mapped[str] = mapped_column(String(512), default="")
    prd_doc: Mapped[str] = mapped_column(String(1024), default="")
    design_doc: Mapped[str] = mapped_column(String(1024), default="")
    bug_ids: Mapped[str] = mapped_column(String(512), default="")

    # 治理
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)
    source: Mapped[str] = mapped_column(String(16), default="manual")
    zentao_id: Mapped[str] = mapped_column(String(32), default="", index=True)
    owner: Mapped[str] = mapped_column(String(64), default="")
    reviewer: Mapped[str] = mapped_column(String(64), default="")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    # 检索
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    embed_hash: Mapped[str] = mapped_column(String(64), default="")

    attachments: Mapped[list["Attachment"]] = relationship(
        back_populates="case", cascade="all, delete-orphan", lazy="selectin")


class CaseHistory(Base):
    __tablename__ = "case_history"
    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("test_cases.id", ondelete="CASCADE"), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    snapshot: Mapped[dict] = mapped_column(JSON)
    changed_by: Mapped[str] = mapped_column(String(64), default="")
    note: Mapped[str] = mapped_column(String(256), default="")
    changed_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


def _current_revision_value(column):
    return (select(column)
            .where(CaseHistory.case_id == TestCase.id, CaseHistory.revision == TestCase.revision)
            .order_by(CaseHistory.id.desc()).limit(1).correlate(TestCase).scalar_subquery())


# Background vector writes touch updated_at. Show the edit time and author of the
# same revision instead. Load these expressions together only for case displays.
TestCase.revised_at = column_property(
    func.coalesce(_current_revision_value(CaseHistory.changed_at), TestCase.updated_at),
    deferred=True, group="case_activity")
TestCase.updated_by = column_property(
    func.coalesce(func.nullif(_current_revision_value(CaseHistory.changed_by), ""),
                  case((TestCase.revision == 1, TestCase.owner), else_="")),
    deferred=True, group="case_activity")


class Attachment(Base):
    __tablename__ = "attachments"
    # Step snapshots may still refer to removed files. Never recycle their row IDs.
    __table_args__ = {"sqlite_autoincrement": True}
    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int | None] = mapped_column(ForeignKey("test_cases.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(32), default="attachment")  # image / attachment / prd / design
    filename: Mapped[str] = mapped_column(String(256))
    stored_path: Mapped[str] = mapped_column(String(512))
    object_key: Mapped[str | None] = mapped_column(String(255))
    mime: Mapped[str] = mapped_column(String(128), default="")
    size: Mapped[int] = mapped_column(Integer, default=0)
    caption: Mapped[str] = mapped_column(Text, default="")         # 图片描述/OCR摘要，参与检索
    extracted_text: Mapped[str] = mapped_column(Text, default="")  # Word/PDF/图片完整提取文本，供生成用例
    # 来源：upload / zentao_story / zentao_task / zentao_file / yuque / feishu / figma
    source_type: Mapped[str] = mapped_column(String(32), default="upload")
    source_url: Mapped[str] = mapped_column(String(1024), default="")
    uploaded_by: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    case: Mapped[TestCase | None] = relationship(back_populates="attachments")


class GenerationJob(Base):
    """One owner-scoped, resumable requirement snapshot, including reviewed cards."""
    __tablename__ = "generation_jobs"
    rating: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    rating_comment: Mapped[str] = mapped_column(Text, default="", server_default="")
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    owner: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(256))
    status: Mapped[str] = mapped_column(String(24))
    state: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class RatingImage(Base):
    """Private review screenshots, separate from the source materials sent to AI."""
    __tablename__ = "rating_images"
    __table_args__ = {"sqlite_autoincrement": True}
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("generation_jobs.id", ondelete="CASCADE"), index=True)
    media_type: Mapped[str] = mapped_column(String(32))
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    object_key: Mapped[str | None] = mapped_column(String(255))


class DraftReceipt(Base):
    __tablename__ = "draft_receipts"
    job_id: Mapped[str] = mapped_column(ForeignKey("generation_jobs.id"), primary_key=True)
    draft_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("test_cases.id"), unique=True)


class Operation(Base):
    __tablename__ = "operation_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    actor: Mapped[str] = mapped_column(String(64), index=True)
    action: Mapped[str] = mapped_column(String(64), index=True)
    target: Mapped[str] = mapped_column(Text)
    detail: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class BatchChange(Base):
    __tablename__ = "batch_changes"
    operation_id: Mapped[int] = mapped_column(ForeignKey("operation_logs.id"), primary_key=True)
    changes: Mapped[list] = mapped_column(JSON)
    search_text: Mapped[str] = mapped_column(Text)
    undo_id: Mapped[int | None] = mapped_column(ForeignKey("operation_logs.id"), nullable=True)
    legacy_key: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)


class SystemParameter(Base):
    __tablename__ = "system_parameters"
    key: Mapped[str] = mapped_column(String(96), primary_key=True)
    value: Mapped[int] = mapped_column(Integer)


class UserMemoryPreference(Base):
    """账号级长期记忆开关与自动沉淀偏好。"""
    __tablename__ = "user_memory_preferences"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    auto_extract: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class UserMemory(Base):
    """员工个人长期记忆（仅本人可见，按 user_id 隔离；冲突时以团队 AI 知识库为准）。"""
    __tablename__ = "user_memories"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    category: Mapped[str] = mapped_column(String(16), default="episode", index=True)  # profile | episode
    product: Mapped[str] = mapped_column(String(128), default="")
    content: Mapped[str] = mapped_column(Text)
    source_query: Mapped[str] = mapped_column(String(240), default="")
    pinned: Mapped[bool] = mapped_column(Boolean, default=False)
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    hit_count: Mapped[int] = mapped_column(Integer, default=0)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
