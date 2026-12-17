"""调查启动、运行尝试与证据板的 HTTP 模型。"""

from datetime import datetime
from typing import Literal, Self
from uuid import UUID

from pydantic import Field, JsonValue, model_validator

from opsswarm.control_plane.incident_schemas import IncidentResponse
from opsswarm.control_plane.schemas import StrictApiModel
from opsswarm.experience.context_policy import CoordinationExperiencePolicy
from opsswarm.investigation.attempts import (
    InvestigationAttemptStatus,
    ModelPricing,
    ModelUsageTelemetry,
)
from opsswarm.investigation.budget.contracts import CallBudgetPolicy
from opsswarm.investigation.budget.model_contracts import ModelBudgetPolicy
from opsswarm.investigation.context.contracts import ContextPolicyVersion
from opsswarm.investigation.context.review_policy import ReviewEvidencePolicy
from opsswarm.investigation.context.selection import resolve_context_policy
from opsswarm.investigation.coordination.contracts import CoordinationPolicy
from opsswarm.investigation.loop.repetition import RepeatReadHintPolicy
from opsswarm.investigation.models import (
    EvidenceKind,
    EvidenceRelation,
    HypothesisStatus,
    InvestigationConclusion,
    InvestigationDataSourceMode,
    InvestigationMetrics,
    InvestigationMode,
    InvestigationRunResult,
    InvestigationRunStatus,
    RootCause,
    WorkItemError,
    WorkItemStatus,
)
from opsswarm.investigation.persistence import (
    StartedInvestigation,
    StoredEvidenceBoard,
    StoredEvidenceItem,
    StoredHypothesis,
    StoredHypothesisEvidence,
    StoredInvestigationAttempt,
    StoredInvestigationRun,
    StoredSpecialistReport,
)
from opsswarm.investigation.tasks.evidence import EvidencePolicyVersion
from opsswarm.investigation.workflow_versions import (
    InvestigationGraphVersion,
    WorkflowVersion,
)


class StartInvestigationRequest(StrictApiModel):
    """开始调查动作的乐观锁与审计信息。"""

    expected_version: int = Field(ge=1)
    actor_id: str | None = Field(default=None, min_length=1, max_length=100)
    reason: str = Field(min_length=1, max_length=500)
    mode: Literal[InvestigationMode.MULTI_AGENT] = InvestigationMode.MULTI_AGENT
    data_source_mode: Literal[InvestigationDataSourceMode.LIVE] = InvestigationDataSourceMode.LIVE
    workflow_version: Literal[WorkflowVersion.V3] = WorkflowVersion.V3
    call_budget: CallBudgetPolicy | None = None
    model_budget: ModelBudgetPolicy | Literal["deployment"]
    context_policy_version: ContextPolicyVersion | None = None
    evidence_read_policy: Literal["evidence-page-v1"] | None = None
    review_evidence_policy: ReviewEvidencePolicy | None = None
    repeat_read_hint_policy: RepeatReadHintPolicy | None = None
    coordination_policy: CoordinationPolicy | None = None
    coordination_experience_policy_version: CoordinationExperiencePolicy | None = None

    @model_validator(mode="after")
    def validate_workflow(self) -> Self:
        if (
            "context_policy_version" in self.model_fields_set
            and self.context_policy_version is None
        ):
            raise ValueError("context_policy_version 省略时使用默认策略，不能显式设为 null")
        if (
            "coordination_experience_policy_version" in self.model_fields_set
            and self.coordination_experience_policy_version is None
        ):
            raise ValueError("coordination_experience_policy_version 省略时禁用，不能显式设为 null")
        if self.model_budget == "deployment":
            if self.context_policy_version not in (None, "summary-context-v1"):
                raise ValueError("v3 调查必须固定 summary-context-v1 上下文策略")
        else:
            resolve_context_policy(
                self.workflow_version,
                self.model_budget,
                self.context_policy_version,
            )
        return self


class InvestigationRunResponse(StrictApiModel):
    """持久化调查运行的 HTTP 表示。"""

    id: UUID
    incident_id: UUID
    mode: InvestigationMode
    data_source_mode: InvestigationDataSourceMode
    status: InvestigationRunStatus
    prompt_version: str
    workflow_version: WorkflowVersion = WorkflowVersion.V1
    graph_version: InvestigationGraphVersion | None = None
    coordination_policy_version: Literal["dynamic-coordination-v1"] | None = None
    coordination_experience_policy_version: CoordinationExperiencePolicy | None = None
    coordination_policy: CoordinationPolicy | None = None
    call_budget: CallBudgetPolicy | None = None
    model_budget: ModelBudgetPolicy | None = None
    graph_thread_id: str | None
    context_policy_version: ContextPolicyVersion | None = None
    working_summary_policy_version: (
        Literal["task-working-summary-v1", "task-working-summary-page-v2"] | None
    ) = None
    evidence_read_policy: Literal["evidence-page-v1"] | None = None
    summary_input_policy: Literal["summary-projection-v1"] | None = None
    review_evidence_policy: ReviewEvidencePolicy | None = None
    repeat_read_hint_policy: RepeatReadHintPolicy | None = None
    evidence_policy_version: EvidencePolicyVersion | None = None
    observation_cutoff_at: datetime | None = None
    model_name: str | None
    result: InvestigationRunResult | None
    metrics: InvestigationMetrics | None
    last_error: WorkItemError | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    updated_at: datetime

    @classmethod
    def from_stored(cls, stored: StoredInvestigationRun) -> Self:
        return cls.model_validate(stored.model_dump())


class InvestigationAttemptResponse(StrictApiModel):
    """不暴露租约令牌的 Worker 尝试审计视图。"""

    id: UUID
    work_item_id: UUID
    attempt_number: int
    status: InvestigationAttemptStatus
    worker_id: str
    model_name: str | None
    pricing: ModelPricing | None
    usage: ModelUsageTelemetry
    started_at: datetime
    lease_expires_at: datetime
    finished_at: datetime | None
    duration_ms: int | None
    will_retry: bool | None
    error: WorkItemError | None

    @classmethod
    def from_stored(cls, stored: StoredInvestigationAttempt) -> Self:
        return cls.model_validate(stored.model_dump(exclude={"investigation_run_id"}))


class InvestigationAttemptListResponse(StrictApiModel):
    """一次调查中按序排列的全部尝试。"""

    investigation_run_id: UUID
    items: tuple[InvestigationAttemptResponse, ...]

    @classmethod
    def from_stored(
        cls,
        run_id: UUID,
        attempts: tuple[StoredInvestigationAttempt, ...],
    ) -> Self:
        return cls(
            investigation_run_id=run_id,
            items=tuple(InvestigationAttemptResponse.from_stored(item) for item in attempts),
        )


class EvidenceItemResponse(StrictApiModel):
    """Evidence Board 中一条可校验内容哈希的规范化证据。"""

    id: UUID
    evidence_id: str
    kind: EvidenceKind
    source: str
    summary: str
    observed_at: datetime
    attributes: dict[str, JsonValue]
    content_hash: str
    created_at: datetime

    @classmethod
    def from_stored(cls, stored: StoredEvidenceItem) -> Self:
        return cls.model_validate(stored.model_dump(exclude={"investigation_run_id"}))


class SpecialistReportResponse(StrictApiModel):
    """专业节点报告及其显式证据引用。"""

    id: UUID
    specialist: EvidenceKind
    summary: str
    findings: tuple[str, ...]
    evidence_ids: tuple[str, ...]
    confidence: float
    created_at: datetime

    @classmethod
    def from_stored(cls, stored: StoredSpecialistReport) -> Self:
        return cls.model_validate(stored.model_dump(exclude={"investigation_run_id"}))


class HypothesisEvidenceResponse(StrictApiModel):
    """确定性规则对一条证据的支持、反驳或上下文判断。"""

    evidence_item_id: UUID
    evidence_id: str
    relation: EvidenceRelation
    rule_code: str
    rationale: str
    created_at: datetime

    @classmethod
    def from_stored(cls, stored: StoredHypothesisEvidence) -> Self:
        return cls.model_validate(stored.model_dump())


class HypothesisResponse(StrictApiModel):
    """主根因假设及完整质疑结果。"""

    id: UUID
    root_cause: RootCause
    statement: str
    confidence: float
    status: HypothesisStatus
    challenge_summary: str
    rule_version: str
    evidence_assessments: tuple[HypothesisEvidenceResponse, ...]
    created_at: datetime

    @classmethod
    def from_stored(cls, stored: StoredHypothesis) -> Self:
        return cls(
            id=stored.id,
            root_cause=stored.root_cause,
            statement=stored.statement,
            confidence=stored.confidence,
            status=stored.status,
            challenge_summary=stored.challenge_summary,
            rule_version=stored.rule_version,
            evidence_assessments=tuple(
                HypothesisEvidenceResponse.from_stored(item) for item in stored.evidence_assessments
            ),
            created_at=stored.created_at,
        )


class EvidenceBoardResponse(StrictApiModel):
    """一次调查可供工程师审查的结论、证据和专业报告。"""

    investigation_run_id: UUID
    status: InvestigationRunStatus
    conclusion: InvestigationConclusion | None
    evidence_items: tuple[EvidenceItemResponse, ...]
    specialist_reports: tuple[SpecialistReportResponse, ...]
    hypotheses: tuple[HypothesisResponse, ...]

    @classmethod
    def from_stored(cls, stored: StoredEvidenceBoard) -> Self:
        return cls(
            investigation_run_id=stored.investigation_run_id,
            status=stored.status,
            conclusion=stored.conclusion,
            evidence_items=tuple(
                EvidenceItemResponse.from_stored(item) for item in stored.evidence_items
            ),
            specialist_reports=tuple(
                SpecialistReportResponse.from_stored(report) for report in stored.specialist_reports
            ),
            hypotheses=tuple(
                HypothesisResponse.from_stored(hypothesis) for hypothesis in stored.hypotheses
            ),
        )


class StartInvestigationResponse(StrictApiModel):
    """原子开始调查后返回事故、运行和持久任务标识。"""

    incident: IncidentResponse
    investigation: InvestigationRunResponse
    work_item_id: UUID
    work_item_status: WorkItemStatus

    @classmethod
    def from_started(cls, started: StartedInvestigation) -> Self:
        return cls(
            incident=IncidentResponse.from_stored(started.incident),
            investigation=InvestigationRunResponse.from_stored(started.run),
            work_item_id=started.work_item.id,
            work_item_status=started.work_item.status,
        )
