"""测试计划与独立执行记录、用例在线评审、用例活性复核数据模型。"""
from datetime import datetime
from uuid import uuid4

from sqlalchemy import DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base

PLAN_STATUSES = {
    "draft": "草稿",
    "active": "进行中",
    "completed": "已完成",
    "archived": "已归档",
}

EXEC_STATUSES = {
    "unexecuted": "未执行",
    "passed": "通过",
    "failed": "失败",
    "blocked": "阻塞",
    "skipped": "跳过",
}

REVIEW_STATUSES = {
    "open": "待评审",
    "in_progress": "评审中",
    "completed": "已完成",
    "closed": "已关闭",
}

REVIEW_ITEM_STATUSES = {
    "pending": "待评审",
    "approved": "评审通过",
    "changes_requested": "需修改",
    "modified": "已修改待复审",
    "rejected": "驳回",
}

COMMENT_RESOLUTIONS = {
    "open": "待修改",
    "fixed": "已修改",
    "verified": "已确认解决",
    "wontfix": "无需修改",
}


class TestPlan(Base):
    """测试计划：支持同一用例被多个测试计划引用，各计划执行结果完全独立。"""
    __test__ = False
    __tablename__ = "test_plans"
    # SQLite can reuse a deleted plan's integer ID. A new plan must never
    # inherit the previous one's retained evidence, even in the same second.
    execution_key: Mapped[str] = mapped_column(String(32), default=lambda: uuid4().hex, server_default="")
    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int] = mapped_column(ForeignKey("libraries.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(256))
    version: Mapped[str] = mapped_column(String(64), default="", index=True)
    product: Mapped[str] = mapped_column(String(128), default="", index=True)
    customer: Mapped[str] = mapped_column(String(96), default="", server_default="")
    environment: Mapped[str] = mapped_column(String(96), default="", server_default="")
    project: Mapped[str] = mapped_column(String(128), default="", index=True)
    owner: Mapped[str] = mapped_column(String(64), default="", index=True)
    status: Mapped[str] = mapped_column(String(24), default="active", index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    start_date: Mapped[str] = mapped_column(String(16), default="")
    end_date: Mapped[str] = mapped_column(String(16), default="")
    created_by: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class TestPlanCase(Base):
    """计划内单条引用用例的独立执行态与指派信息。"""
    __test__ = False
    __tablename__ = "test_plan_cases"
    __table_args__ = (
        UniqueConstraint("plan_id", "case_id"),
        Index("ix_plan_case_lookup", "case_id", "exec_status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("test_plans.id", ondelete="CASCADE"), index=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("test_cases.id", ondelete="CASCADE"), index=True)
    case_revision: Mapped[int] = mapped_column(Integer, default=1)
    assignee: Mapped[str] = mapped_column(String(64), default="", index=True)
    exec_status: Mapped[str] = mapped_column(String(24), default="unexecuted", index=True)
    actual_result: Mapped[str] = mapped_column(Text, default="")
    step_results: Mapped[list] = mapped_column(JSON, default=list)
    bug_ids: Mapped[str] = mapped_column(String(256), default="")
    executed_by: Mapped[str] = mapped_column(String(64), default="", index=True)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    execution_count: Mapped[int] = mapped_column(Integer, default=0)
    added_by: Mapped[str] = mapped_column(String(64), default="")
    added_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, server_default=func.now())


class TestExecutionLog(Base):
    """每次执行动作的历史留痕，用于审计追溯与用例执行频率活性统计。"""
    __test__ = False
    __tablename__ = "test_execution_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    # Deleting a plan or its membership detaches the log, never the case history.
    plan_id: Mapped[int | None] = mapped_column(ForeignKey("test_plans.id", ondelete="SET NULL"), index=True)
    plan_case_id: Mapped[int | None] = mapped_column(ForeignKey("test_plan_cases.id", ondelete="SET NULL"), index=True)
    source_plan_id: Mapped[int | None] = mapped_column(Integer)
    plan_name: Mapped[str] = mapped_column(String(256), default="", server_default="")
    version: Mapped[str] = mapped_column(String(64), default="", server_default="")
    case_id: Mapped[int] = mapped_column(ForeignKey("test_cases.id", ondelete="CASCADE"), index=True)
    case_revision: Mapped[int] = mapped_column(Integer, default=1)
    exec_status: Mapped[str] = mapped_column(String(24))
    actual_result: Mapped[str] = mapped_column(Text, default="")
    bug_ids: Mapped[str] = mapped_column(String(256), default="")
    expectation_snapshot: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    executed_by: Mapped[str] = mapped_column(String(64), index=True)
    executed_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)


class CaseReview(Base):
    """用例库在线评审单：圈选用例并指定评审人。"""
    __tablename__ = "case_reviews"
    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int] = mapped_column(ForeignKey("libraries.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(256))
    description: Mapped[str] = mapped_column(Text, default="")
    reviewers: Mapped[list[str]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(24), default="open", index=True)
    due_date: Mapped[str] = mapped_column(String(16), default="")
    created_by: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class CaseReviewItem(Base):
    """评审单中每条用例的评审状态、版本追踪与评审结论。"""
    __tablename__ = "case_review_items"
    __table_args__ = (UniqueConstraint("review_id", "case_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    review_id: Mapped[int] = mapped_column(ForeignKey("case_reviews.id", ondelete="CASCADE"), index=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("test_cases.id", ondelete="CASCADE"), index=True)
    initial_revision: Mapped[int] = mapped_column(Integer, default=1)
    reviewed_revision: Mapped[int] = mapped_column(Integer, default=1)
    review_status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    conclusion: Mapped[str] = mapped_column(String(500), default="")
    decided_by: Mapped[str] = mapped_column(String(64), default="")
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decisions: Mapped[dict] = mapped_column(JSON, default=dict)


class CaseReviewComment(Base):
    """针对用例具体字段/步骤的评论、回复及修改闭环跟踪。"""
    __tablename__ = "case_review_comments"
    id: Mapped[int] = mapped_column(primary_key=True)
    review_id: Mapped[int] = mapped_column(ForeignKey("case_reviews.id", ondelete="CASCADE"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("case_review_items.id", ondelete="CASCADE"), index=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("test_cases.id", ondelete="CASCADE"), index=True)
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("case_review_comments.id", ondelete="CASCADE"), nullable=True, index=True
    )
    target_field: Mapped[str] = mapped_column(String(64), default="general")
    step_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    target_snapshot: Mapped[str] = mapped_column(String(500), default="")
    content: Mapped[str] = mapped_column(Text)
    resolution: Mapped[str] = mapped_column(String(24), default="open", index=True)
    resolved_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    author: Mapped[str] = mapped_column(String(64), index=True)
    resolved_by: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class CaseFreshnessCheck(Base):
    """用例活性复核确认记录（确认长期未执行用例仍有效，无需产生虚假修订号）。"""
    __tablename__ = "case_freshness_checks"
    case_id: Mapped[int] = mapped_column(ForeignKey("test_cases.id", ondelete="CASCADE"), primary_key=True)
    checked_by: Mapped[str] = mapped_column(String(64))
    checked_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    note: Mapped[str] = mapped_column(String(300), default="")
