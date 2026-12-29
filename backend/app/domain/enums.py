"""跨模块共享的领域状态枚举（StrEnum 兼容 JSON 序列化与历史字符串值）。"""
from enum import StrEnum


class JobStatus(StrEnum):
    READING = "reading"
    TASKS = "tasks"
    QUEUED = "queued"
    ANALYSIS = "analysis"
    DECISION = "decision"
    COVERAGE = "coverage"
    GENERATING = "generating"
    REVIEWING = "reviewing"
    DRAFTS = "drafts"
    PARTIAL = "partial"
    COMPLETED = "completed"
    FAILED = "failed"
    INTERRUPTED = "interrupted"


RUNNING_JOB_STATUSES = (
    JobStatus.READING,
    JobStatus.ANALYSIS,
    JobStatus.GENERATING,
    JobStatus.REVIEWING,
)


class MatrixAction(StrEnum):
    CREATE = "新增"
    SUPPLEMENT = "补充"
    REUSE = "复用"
    PENDING = "待确认"


MATRIX_ACTIONS = frozenset(MatrixAction)


class RefinementDecision(StrEnum):
    KEEP = "保留"
    PENDING = "待确认"
    MERGE = "合并"
    REFERENCE = "仅参考"
    OUT_OF_SCOPE = "范围外"
    EXCLUDED = "已排除"


REFINEMENT_EXCLUDE_DECISIONS = frozenset({
    RefinementDecision.MERGE,
    RefinementDecision.REFERENCE,
    RefinementDecision.OUT_OF_SCOPE,
})
