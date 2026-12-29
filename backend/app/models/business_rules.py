"""A rule belongs to one immutable business scope. Approved and deployed versions may differ."""
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..db import Base


class BusinessRule(Base):
    __tablename__ = "business_rules"
    __table_args__ = (
        UniqueConstraint("library_id", "product", "code", "project", "module", "version", "environment"),
        Index("ix_business_rules_product", "library_id", "product", "code"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int] = mapped_column(ForeignKey("libraries.id"))
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    product: Mapped[str] = mapped_column(String(128))
    code: Mapped[str] = mapped_column(String(48))
    project: Mapped[str] = mapped_column(String(128))
    module: Mapped[str] = mapped_column(String(128))
    version: Mapped[str] = mapped_column(String(64))
    environment: Mapped[str] = mapped_column(String(64))
    draft: Mapped[int | None]
    approved: Mapped[int | None]
    deployed: Mapped[int | None]
    revision: Mapped[int] = mapped_column(default=1)
    __mapper_args__ = {"version_id_col": revision}
    versions: Mapped[list["RuleVersion"]] = relationship(order_by="RuleVersion.number.desc()")


class RuleVersion(Base):
    __tablename__ = "business_rule_versions"
    __table_args__ = (UniqueConstraint("rule_id", "number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    rule_id: Mapped[int] = mapped_column(ForeignKey("business_rules.id"))
    number: Mapped[int]
    title: Mapped[str] = mapped_column(String(128))
    content: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(500))
    owner: Mapped[str] = mapped_column(String(128))
    author: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    allow_ai: Mapped[bool] = mapped_column(default=False)
    allow_product: Mapped[bool] = mapped_column(default=False)
    approved_by: Mapped[str | None] = mapped_column(String(64))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deployed_by: Mapped[str | None] = mapped_column(String(64))
    deployed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    evidence: Mapped[str] = mapped_column(String(500), default="")
    retired_by: Mapped[str | None] = mapped_column(String(64))
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retirement: Mapped[str] = mapped_column(String(500), default="")
