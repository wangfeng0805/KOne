"""企业知识库、附件文档分块与禅道缺陷证据数据模型。"""
from datetime import datetime

from sqlalchemy import (Boolean, DateTime, ForeignKey, Index, JSON, LargeBinary,
                        String, Text, UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..db import Base


class EnterpriseSource(Base):
    __tablename__ = "enterprise_sources"
    __table_args__ = (
        UniqueConstraint("library_id", "url"),
        Index("ix_enterprise_scope", "library_id", "status", "project", "product", "version"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int] = mapped_column(ForeignKey("libraries.id"))
    space_id: Mapped[str] = mapped_column(String(32), default="")
    domain: Mapped[str] = mapped_column(String(128), default="")
    knowledge_type: Mapped[str] = mapped_column(String(128), default="PRD")
    allow_product: Mapped[bool] = mapped_column(Boolean, default=False)
    folder: Mapped[str] = mapped_column(String(128))
    url: Mapped[str] = mapped_column(String(1024))
    source: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(256), default="")
    product: Mapped[str] = mapped_column(String(128))
    module: Mapped[str] = mapped_column(String(128))
    project: Mapped[str] = mapped_column(String(128))
    version: Mapped[str] = mapped_column(String(128))
    allow_ai: Mapped[bool] = mapped_column(Boolean)
    status: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(String(300), default="")
    fingerprint: Mapped[str] = mapped_column(String(64), default="")
    revision: Mapped[int] = mapped_column(default=0)
    parts: Mapped[int] = mapped_column(default=0)
    model: Mapped[str] = mapped_column(String(256), default="")
    updated_by: Mapped[str] = mapped_column(String(64))
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    lock_version: Mapped[int] = mapped_column(default=1)
    __mapper_args__ = {"version_id_col": lock_version}


class EnterprisePassage(Base):
    __tablename__ = "enterprise_passages"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    source_id: Mapped[int] = mapped_column(
        ForeignKey("enterprise_sources.id", ondelete="CASCADE"), index=True
    )
    location: Mapped[str] = mapped_column(String(350))
    text: Mapped[str] = mapped_column(Text)
    terms: Mapped[dict] = mapped_column(JSON)
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary)


class EnterpriseChange(Base):
    """Retain an audit trail after revocation, without preserving superseded text."""
    __tablename__ = "enterprise_changes"
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(
        ForeignKey("enterprise_sources.id", ondelete="CASCADE"), index=True
    )
    revision: Mapped[int]
    actor: Mapped[str] = mapped_column(String(64))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    result: Mapped[str] = mapped_column(String(16))
    parts: Mapped[int]
    allow_ai: Mapped[bool]


class KnowledgeDocument(Base):
    __tablename__ = "knowledge_documents"
    attachment_id: Mapped[int] = mapped_column(ForeignKey("attachments.id", ondelete="CASCADE"), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    visual: Mapped[bytes | None] = mapped_column(LargeBinary)
    warning: Mapped[str] = mapped_column(Text, default="")
    parts: Mapped[list["DocumentChunk"]] = relationship(cascade="all, delete-orphan", lazy="selectin")


class DocumentChunk(Base):
    __tablename__ = "document_chunks"
    id: Mapped[int] = mapped_column(primary_key=True)
    attachment_id: Mapped[int] = mapped_column(
        ForeignKey("knowledge_documents.attachment_id", ondelete="CASCADE"), index=True)
    location: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary)


class BugEvidence(Base):
    """Pinned input for a single review. The model sees only the verified rule."""
    __tablename__ = "bug_evidence"
    attachment_id: Mapped[int] = mapped_column(
        ForeignKey("attachments.id", ondelete="CASCADE"), primary_key=True
    )
    library_id: Mapped[int] = mapped_column(ForeignKey("libraries.id", ondelete="CASCADE"))
    project: Mapped[str] = mapped_column(String(96))
    story_id: Mapped[str] = mapped_column(String(10))
    actual: Mapped[str] = mapped_column(Text)
