"""调查运行和持久任务的框架无关读取模型。"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import JsonValue

from opsswarm.experience.context_policy import CoordinationExperiencePolicy
from opsswarm.incidents.persistence import StoredIncident
from opsswarm.investigation.attempts import (
    InvestigationAttemptStatus,
    ModelPricing,
    ModelUsageTelemetry,
)
from opsswarm.investigation.budget.contracts import CallBudgetPolicy
from opsswarm.investigation.budget.model_contracts import ModelBudgetPolicy
from opsswarm.investigation.context.contracts import ContextPolicyVersion
from opsswarm.investigation.context.review_policy import ReviewEvidencePolicy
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
    InvestigationRequest,
    InvestigationRunResult,
    InvestigationRunStatus,
    RootCause,
    SpecialistReport,
    StrictModel,
    WorkItemError,
    WorkItemKind,
    WorkItemStatus,
)
from opsswarm.investigation.tasks.evidence import EvidencePolicyVersion
from opsswarm.investigation.workflow_versions import InvestigationGraphVersion, WorkflowVersion
from opsswarm.observability import TraceContextCarrier


class StoredInvestigationRun(StrictModel):
    """业务库中的一次调查运行快照。"""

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
    graph_thread_id: str | None
    model_name: str | None
    result: InvestigationRunResult | None
    metrics: InvestigationMetrics | None
    last_error: WorkItemError | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    updated_at: datetime


class StoredWorkItem(StrictModel):
    """持久任务及当前租约快照。"""

    id: UUID
    investigation_run_id: UUID
    kind: WorkItemKind
    status: WorkItemStatus
    idempotency_key: str
    available_at: datetime
    locked_by: str | None
    locked_until: datetime | None
    lease_token: UUID | None
    attempt_count: int
    max_attempts: int
    last_error: WorkItemError | None
    trace_context: TraceContextCarrier | None = None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None


class StoredInvestigationAttempt(StrictModel):
    """一次已持久租约处理尝试，不暴露内部租约令牌。"""

    id: UUID
    investigation_run_id: UUID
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


class StoredEvidenceItem(StrictModel):
    """Evidence Board 中一条规范化证据的业务快照。"""

    id: UUID
    investigation_run_id: UUID
    evidence_id: str
    kind: EvidenceKind
    source: str
    summary: str
    observed_at: datetime
    attributes: dict[str, JsonValue]
    content_hash: str
    created_at: datetime


class StoredSpecialistReport(StrictModel):
    """专业报告及其同一次调查内的证据引用。"""

    id: UUID
    investigation_run_id: UUID
    specialist: EvidenceKind
    summary: str
    findings: tuple[str, ...]
    evidence_ids: tuple[str, ...]
    confidence: float
    created_at: datetime

    def to_domain(self) -> SpecialistReport:
        """转换为不带数据库标识的专业报告值对象。"""

        return SpecialistReport(
            specialist=self.specialist,
            summary=self.summary,
            findings=self.findings,
            evidence_ids=self.evidence_ids,
            confidence=self.confidence,
        )


class StoredHypothesisEvidence(StrictModel):
    """持久化假设对一条证据的质疑判断。"""

    evidence_item_id: UUID
    evidence_id: str
    relation: EvidenceRelation
    rule_code: str
    rationale: str
    created_at: datetime


class StoredHypothesis(StrictModel):
    """主根因假设、状态及完整证据关系。"""

    id: UUID
    investigation_run_id: UUID
    root_cause: RootCause
    statement: str
    confidence: float
    status: HypothesisStatus
    challenge_summary: str
    rule_version: str
    evidence_assessments: tuple[StoredHypothesisEvidence, ...]
    created_at: datetime


class StoredEvidenceBoard(StrictModel):
    """工程师审查一次调查所需的完整证据视图。"""

    investigation_run_id: UUID
    status: InvestigationRunStatus
    conclusion: InvestigationConclusion | None
    evidence_items: tuple[StoredEvidenceItem, ...]
    specialist_reports: tuple[StoredSpecialistReport, ...]
    hypotheses: tuple[StoredHypothesis, ...]


@dataclass(frozen=True, slots=True)
class StartedInvestigation:
    """开始调查事务一次返回的三个一致快照。"""

    incident: StoredIncident
    run: StoredInvestigationRun
    work_item: StoredWorkItem


@dataclass(frozen=True, slots=True)
class ClaimedInvestigation:
    """Worker 领取后执行处理器所需的最小上下文。"""

    run: StoredInvestigationRun
    work_item: StoredWorkItem
    attempt: StoredInvestigationAttempt
    request: InvestigationRequest
