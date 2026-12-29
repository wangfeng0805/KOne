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


class ArchiveDocument(Base):
    """底层历史文档搜索与纯化池：默认待核验，严禁小卡自动召回，仅人工检索、标定与勾选喂 AI。"""
    __tablename__ = "archive_documents"
    __table_args__ = (
        UniqueConstraint("library_id", "source_key"),
        Index("ix_archive_scope", "library_id", "status", "is_release_log", "doc_updated_at"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int] = mapped_column(ForeignKey("libraries.id", ondelete="CASCADE"), index=True)
    source_key: Mapped[str] = mapped_column(String(256))
    source_type: Mapped[str] = mapped_column(String(16), default="yuque")
    repo: Mapped[str] = mapped_column(String(128), default="", index=True)
    doc_type: Mapped[str] = mapped_column(String(32), default="PRD", index=True)
    is_release_log: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    title: Mapped[str] = mapped_column(String(512), index=True)
    folder_path: Mapped[str] = mapped_column(String(512), default="")
    slug: Mapped[str] = mapped_column(String(128), default="", index=True)
    url: Mapped[str] = mapped_column(String(1024), default="")
    local_path: Mapped[str] = mapped_column(String(1024), default="")
    # File metadata is private to the archive. Omit it from list/search queries.
    object_manifest: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), deferred=True)
    product: Mapped[str] = mapped_column(String(128), default="", index=True)
    module_name: Mapped[str] = mapped_column(String(128), default="", server_default="", index=True)
    module_names: Mapped[list] = mapped_column(JSON, default=list)
    project: Mapped[str] = mapped_column(String(128), default="", index=True)
    doc_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    doc_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(24), default="unverified", index=True)
    deprecation_note: Mapped[str] = mapped_column(Text, default="")
    replaced_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("archive_documents.id", ondelete="SET NULL"), nullable=True
    )
    promoted_source_id: Mapped[int | None] = mapped_column(
        ForeignKey("enterprise_sources.id", ondelete="SET NULL"), nullable=True
    )
    linked_stories: Mapped[list] = mapped_column(JSON, default=list)
    suspect_deprecated: Mapped[bool] = mapped_column(Boolean, default=False)
    body_text: Mapped[str] = mapped_column(Text, default="")
    image_notes: Mapped[str] = mapped_column(Text, default="", server_default="")
    excerpt: Mapped[str] = mapped_column(String(500), default="")
    char_count: Mapped[int] = mapped_column(default=0)
    content_hash: Mapped[str] = mapped_column(String(64), default="")
    reviewed_by: Mapped[str] = mapped_column(String(64), default="")
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class FeatureSpec(Base):
    """产品 → 模块 → 功能点 当前态 PRD 澄清工作区模型（单一现行真相，挂载多份历史文档）。"""
    __tablename__ = "feature_specs"
    __table_args__ = (
        Index("ix_feature_spec_scope", "library_id", "product", "module_name", "status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int] = mapped_column(ForeignKey("libraries.id", ondelete="CASCADE"), index=True)
    module_id: Mapped[int | None] = mapped_column(
        ForeignKey("modules.id", ondelete="SET NULL"), nullable=True, index=True
    )
    product: Mapped[str] = mapped_column(String(128), index=True)
    module_name: Mapped[str] = mapped_column(String(128), default="", index=True)
    name: Mapped[str] = mapped_column(String(256))
    project: Mapped[str] = mapped_column(String(128), default="")
    version: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(24), default="draft", index=True)
    summary: Mapped[str] = mapped_column(String(500), default="")
    current_prd: Mapped[str] = mapped_column(Text, default="")
    clarification_notes: Mapped[str] = mapped_column(Text, default="")
    promoted_source_id: Mapped[int | None] = mapped_column(
        ForeignKey("enterprise_sources.id", ondelete="SET NULL"), nullable=True
    )
    updated_by: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PrdTemplateSettings(Base):
    """系统共用的 PRD 模板目录，乐观锁防止管理员互相覆盖。"""
    __tablename__ = "prd_template_settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    items: Mapped[list] = mapped_column(JSON)
    default_id: Mapped[str] = mapped_column(String(64))
    revision: Mapped[int] = mapped_column(default=1)
    __mapper_args__ = {"version_id_col": revision}


class PrdFile(Base):
    """独立文件与目录现行 PRD 分开，归档副本只创建一次。"""
    __tablename__ = "prd_files"
    feature_id: Mapped[int] = mapped_column(ForeignKey("feature_specs.id", ondelete="CASCADE"), primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    archive_id: Mapped[int | None] = mapped_column(ForeignKey("archive_documents.id", ondelete="SET NULL"), unique=True)


class FeatureSpecDocument(Base):
    """功能点与底层历史归档文档的多对多关联。"""
    __tablename__ = "feature_spec_documents"
    feature_id: Mapped[int] = mapped_column(
        ForeignKey("feature_specs.id", ondelete="CASCADE"), primary_key=True
    )
    archive_doc_id: Mapped[int] = mapped_column(
        ForeignKey("archive_documents.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    relation: Mapped[str] = mapped_column(String(24), default="reference")
    note: Mapped[str] = mapped_column(String(300), default="")
    added_by: Mapped[str] = mapped_column(String(64), default="")
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class FeaturePrdRevision(Base):
    """一次正文保存。知识库的发布修订号与这里的编辑历史各自独立。"""
    __tablename__ = "feature_prd_revisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    feature_id: Mapped[int] = mapped_column(ForeignKey("feature_specs.id", ondelete="CASCADE"), index=True)
    actor: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    current_prd: Mapped[str] = mapped_column(Text)


class FeaturePrdImage(Base):
    """未保存的图片仅上传者可见，首次写入正文后与历史正文一同保留。"""
    __tablename__ = "feature_prd_images"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    feature_id: Mapped[int] = mapped_column(ForeignKey("feature_specs.id", ondelete="CASCADE"), index=True)
    actor: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attached: Mapped[bool] = mapped_column(Boolean, default=False)
    media_type: Mapped[str] = mapped_column(String(40))
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    object_key: Mapped[str | None] = mapped_column(String(255))


class PrdDesignSnapshot(Base):
    """One immutable source record per PRD image. Body revisions keep the image ID."""
    __tablename__ = "prd_design_snapshots"
    image_id: Mapped[str] = mapped_column(
        ForeignKey("feature_prd_images.id", ondelete="CASCADE"), primary_key=True
    )
    file_key: Mapped[str] = mapped_column(String(128), index=True)
    node_id: Mapped[str] = mapped_column(String(48))
    version: Mapped[str] = mapped_column(String(128))
    source_url: Mapped[str] = mapped_column(String(512))
    title: Mapped[str] = mapped_column(String(512))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class FeaturePrdLike(Base):
    """PRD 文档底部点赞记录（每人每文档一条）。"""
    __tablename__ = "feature_prd_likes"
    feature_id: Mapped[int] = mapped_column(
        ForeignKey("feature_specs.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    actor_name: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class FeaturePrdComment(Base):
    """PRD 文档评论（支持附带已上传的图片 ID）。"""
    __tablename__ = "feature_prd_comments"
    id: Mapped[int] = mapped_column(primary_key=True)
    feature_id: Mapped[int] = mapped_column(
        ForeignKey("feature_specs.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    actor: Mapped[str] = mapped_column(String(64))
    actor_name: Mapped[str] = mapped_column(String(64), default="")
    content: Mapped[str] = mapped_column(Text, default="")
    image_ids: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class KnowledgeGrant(Base):
    """Project labels are scoped to a library. An empty project is general material."""
    __tablename__ = "knowledge_project_grants"
    library_id: Mapped[int] = mapped_column(ForeignKey("libraries.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    project: Mapped[str] = mapped_column(String(128), primary_key=True)
    access: Mapped[str] = mapped_column(String(16))
    confidential: Mapped[bool] = mapped_column(Boolean, default=False)
    revision: Mapped[int] = mapped_column(default=1)
    __mapper_args__ = {"version_id_col": revision}


class KnowledgePolicy(Base):
    """Cloud consent, learning disclosure and approved answers apply to one reviewed revision."""
    __tablename__ = "knowledge_document_policies"
    source_id: Mapped[int] = mapped_column(ForeignKey("enterprise_sources.id", ondelete="CASCADE"), primary_key=True)
    revision: Mapped[int]
    level: Mapped[str] = mapped_column(String(16))
    allow_cloud: Mapped[bool] = mapped_column(Boolean)
    allow_original: Mapped[bool] = mapped_column(Boolean)
    summary: Mapped[str] = mapped_column(String(400), default="")
    expected: Mapped[int] = mapped_column(default=1)
    __mapper_args__ = {"version_id_col": expected}


class ArchivePolicyBinding(Base):
    """Keep an archive's restrictions when taking it out of the searchable corpus."""
    __tablename__ = "knowledge_archive_policies"
    archive_id: Mapped[int] = mapped_column(ForeignKey("archive_documents.id", ondelete="CASCADE"), primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("enterprise_sources.id", ondelete="CASCADE"), primary_key=True)
