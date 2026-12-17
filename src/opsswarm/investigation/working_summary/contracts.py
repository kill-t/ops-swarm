"""工作摘要保留原报告与不可变来源，不推断缺失的问题分类。"""

from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from opsswarm.investigation.context.evidence_contracts import EvidenceCatalogGroup
from opsswarm.investigation.models import SpecialistReport
from opsswarm.investigation.tasks.contracts import TaskAssignment, TaskModel
from opsswarm.investigation.working_summary.hashing import material_hash, serialized_size

SummaryPolicyVersion = Literal["task-working-summary-v1", "task-working-summary-page-v2"]
SUMMARY_VERSION: SummaryPolicyVersion = "task-working-summary-v1"
PAGE_SUMMARY_VERSION: SummaryPolicyVersion = "task-working-summary-page-v2"
CoverageOffset = Annotated[int, Field(ge=0, le=16384, strict=True)]


class EvidenceReadCoverage(TaskModel):
    """保留真实读取过的属性字节范围，不把末页或部分证据冒充全文。"""

    evidence_id: str = Field(min_length=1, max_length=100, pattern=r"^[a-z0-9][a-z0-9-]*$")
    attributes_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    total_bytes: int = Field(ge=2, le=16384, strict=True)
    ranges: tuple[tuple[CoverageOffset, CoverageOffset], ...] = Field(min_length=1, max_length=160)
    complete: bool = Field(strict=True)

    @model_validator(mode="after")
    def require_canonical_ranges(self) -> Self:
        previous_end = -1
        for start, end in self.ranges:
            if not 0 <= start < end <= self.total_bytes or start <= previous_end:
                raise ValueError("已读范围必须有界、有序且已合并重叠或相邻区间")
            previous_end = end
        if self.complete != (self.ranges == ((0, self.total_bytes),)):
            raise ValueError("完整读取标记与实际覆盖范围不一致")
        return self


class SummaryCallReference(TaskModel):
    call_id: UUID
    attempt_id: UUID
    sequence: int = Field(ge=1)
    invocation_index: int = Field(ge=0, le=99)
    kind: Literal["model", "tool"]
    operation: str = Field(min_length=1, max_length=32)
    status: Literal["succeeded", "failed", "unknown"]
    error_code: str | None = Field(max_length=100)


class TaskWorkingSummary(TaskModel):
    version: SummaryPolicyVersion = SUMMARY_VERSION
    investigation_run_id: UUID
    task_id: UUID
    attempt_id: UUID
    assignment: TaskAssignment
    report: SpecialistReport
    result_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_call_id: UUID
    source_result_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    evidence_catalog: EvidenceCatalogGroup
    read_evidence_ids: tuple[str, ...] = Field(max_length=20)
    calls: tuple[SummaryCallReference, ...] = Field(min_length=1, max_length=160)
    read_coverage: tuple[EvidenceReadCoverage, ...] | None = Field(default=None, max_length=20)

    @model_serializer(mode="wrap")
    def preserve_legacy_serialization(
        self, handler: SerializerFunctionWrapHandler
    ) -> dict[str, Any]:
        value: dict[str, Any] = handler(self)
        if self.read_coverage is None:
            value.pop("read_coverage", None)
        return value

    @model_validator(mode="after")
    def validate_content(self) -> Self:
        ids = {e.evidence_id for e in self.evidence_catalog.entries}
        if (
            self.task_id != self.evidence_catalog.task_id
            or self.assignment.role != self.report.specialist
            or self.assignment.role != self.evidence_catalog.role
            or not set(self.report.evidence_ids) <= set(self.read_evidence_ids) <= ids
            or len(set(self.read_evidence_ids)) != len(self.read_evidence_ids)
            or len({c.call_id for c in self.calls}) != len(self.calls)
            or len({c.sequence for c in self.calls}) != len(self.calls)
            or not any(
                c.call_id == self.source_call_id
                and c.attempt_id == self.attempt_id
                and c.status == "succeeded"
                for c in self.calls
            )
        ):
            raise ValueError("工作摘要归属、已读引用或来源调用不一致")
        if self.version == SUMMARY_VERSION:
            if self.read_coverage is not None:
                raise ValueError("旧摘要不能添加分页覆盖事实")
        elif self.read_coverage is None or (
            {entry.evidence_id for entry in self.read_coverage} != set(self.read_evidence_ids)
            or len(self.read_coverage) != len(self.read_evidence_ids)
        ):
            raise ValueError("分页摘要必须明确覆盖所有已读证据")
        if serialized_size(self) > 131072:
            raise ValueError("工作摘要超过 128 KiB，不能静默裁剪")
        return self


class WorkingSummaryRecord(TaskModel):
    task_id: UUID
    investigation_run_id: UUID
    attempt_id: UUID
    version: SummaryPolicyVersion
    summary: TaskWorkingSummary
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    created_at: AwareDatetime

    @model_validator(mode="after")
    def validate_record(self) -> Self:
        if (
            self.summary.task_id != self.task_id
            or self.summary.investigation_run_id != self.investigation_run_id
            or self.summary.attempt_id != self.attempt_id
            or self.summary.version != self.version
            or material_hash(self.summary) != self.content_sha256
        ):
            raise ValueError("工作摘要记录归属或散列不一致")
        return self
