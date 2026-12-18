"""数据模型。

用例库(Library) → 模块树(Module，任意层级：模块/一级菜单/二级菜单) → 用例(TestCase)
"""
from datetime import datetime

from sqlalchemy import (JSON, DateTime, ForeignKey, Integer, LargeBinary, String, Text,
                        UniqueConstraint, func)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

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
    # [{"step": "...", "expected": "...", "level": 0}]，level=1 表示上一条的子级步骤
    steps: Mapped[list] = mapped_column(JSON, default=list)
    case_type: Mapped[str] = mapped_column(String(32), default="功能测试")
    stage: Mapped[str] = mapped_column(String(256), default="")        # 多个阶段用逗号分隔
    priority: Mapped[int] = mapped_column(Integer, default=3)          # 1 最高 – 4 最低
    keywords: Mapped[str] = mapped_column(String(512), default="")
    version: Mapped[str] = mapped_column(String(64), default="")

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


class Attachment(Base):
    __tablename__ = "attachments"
    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int | None] = mapped_column(ForeignKey("test_cases.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(32), default="attachment")  # image / attachment / prd / design
    filename: Mapped[str] = mapped_column(String(256))
    stored_path: Mapped[str] = mapped_column(String(512))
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
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    owner: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(256))
    status: Mapped[str] = mapped_column(String(24))
    state: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class DraftReceipt(Base):
    __tablename__ = "draft_receipts"
    job_id: Mapped[str] = mapped_column(ForeignKey("generation_jobs.id"), primary_key=True)
    draft_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("test_cases.id"), unique=True)
