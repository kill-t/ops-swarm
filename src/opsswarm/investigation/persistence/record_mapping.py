"""调查 ORM 记录到既有读取模型的转换，不执行数据库访问。"""

from typing import Literal, cast

from opsswarm.experience.context_policy import CoordinationExperiencePolicy
from opsswarm.investigation.attempts import (
    InvestigationAttemptStatus,
    ModelPricing,
    ModelUsageTelemetry,
)
from opsswarm.investigation.budget.contracts import CallBudgetPolicy
from opsswarm.investigation.budget.model_contracts import ModelBudgetPolicy
from opsswarm.investigation.context.contracts import (
    ContextPolicyVersion,
)
from opsswarm.investigation.context.review_policy import ReviewEvidencePolicy
from opsswarm.investigation.coordination.contracts import CoordinationPolicy
from opsswarm.investigation.loop.repetition import RepeatReadHintPolicy
from opsswarm.investigation.models import (
    EvidenceKind,
    EvidenceRelation,
    HypothesisStatus,
    InvestigationDataSourceMode,
    InvestigationMetrics,
    InvestigationMode,
    InvestigationRunResult,
    InvestigationRunStatus,
    RootCause,
    WorkItemError,
    WorkItemKind,
    WorkItemStatus,
)
from opsswarm.investigation.persistence.records import (
    StoredEvidenceItem,
    StoredHypothesis,
    StoredHypothesisEvidence,
    StoredInvestigationAttempt,
    StoredInvestigationRun,
    StoredSpecialistReport,
    StoredWorkItem,
)
from opsswarm.investigation.persistence.tables import (
    EvidenceItemRow,
    HypothesisEvidenceRow,
    HypothesisRow,
    InvestigationAttemptRow,
    InvestigationRunRow,
    SpecialistReportRow,
    WorkItemRow,
)
from opsswarm.investigation.tasks.evidence import EvidencePolicyVersion
from opsswarm.investigation.workflow_versions import (
    InvestigationGraphVersion,
    WorkflowVersion,
)
from opsswarm.observability import TraceContextCarrier


def stored_run(
    row: InvestigationRunRow,
    *,
    coordination_policy: CoordinationPolicy | None = None,
) -> StoredInvestigationRun:
    return StoredInvestigationRun(
        id=row.id,
        incident_id=row.incident_id,
        mode=InvestigationMode(row.mode),
        data_source_mode=InvestigationDataSourceMode(row.data_source_mode),
        status=InvestigationRunStatus(row.status),
        prompt_version=row.prompt_version,
        workflow_version=WorkflowVersion(row.workflow_version),
        graph_version=cast(InvestigationGraphVersion | None, row.graph_version),
        coordination_policy_version=cast(
            Literal["dynamic-coordination-v1"] | None,
            row.coordination_policy_version,
        ),
        coordination_experience_policy_version=cast(
            CoordinationExperiencePolicy | None,
            row.coordination_experience_policy_version,
        ),
        coordination_policy=coordination_policy,
        call_budget=CallBudgetPolicy.model_validate(row.call_budget) if row.call_budget else None,
        context_policy_version=cast(ContextPolicyVersion | None, row.context_policy_version),
        working_summary_policy_version=cast(
            Literal["task-working-summary-v1", "task-working-summary-page-v2"] | None,
            row.working_summary_policy_version,
        ),
        evidence_read_policy=cast(Literal["evidence-page-v1"] | None, row.evidence_read_policy),
        summary_input_policy=cast(
            Literal["summary-projection-v1"] | None, row.summary_input_policy
        ),
        review_evidence_policy=cast(ReviewEvidencePolicy | None, row.review_evidence_policy),
        repeat_read_hint_policy=cast(RepeatReadHintPolicy | None, row.repeat_read_hint_policy),
        evidence_policy_version=cast(EvidencePolicyVersion | None, row.evidence_policy_version),
        observation_cutoff_at=row.observation_cutoff_at,
        model_budget=ModelBudgetPolicy.model_validate(row.model_budget)
        if row.model_budget
        else None,
        graph_thread_id=row.graph_thread_id,
        model_name=row.model_name,
        result=(
            InvestigationRunResult.model_validate(row.result) if row.result is not None else None
        ),
        metrics=(
            InvestigationMetrics.model_validate(row.metrics) if row.metrics is not None else None
        ),
        last_error=WorkItemError.model_validate(row.last_error)
        if row.last_error is not None
        else None,
        created_at=row.created_at,
        started_at=row.started_at,
        completed_at=row.completed_at,
        updated_at=row.updated_at,
    )


def stored_work_item(row: WorkItemRow) -> StoredWorkItem:
    return StoredWorkItem(
        id=row.id,
        investigation_run_id=row.investigation_run_id,
        kind=WorkItemKind(row.kind),
        status=WorkItemStatus(row.status),
        idempotency_key=row.idempotency_key,
        available_at=row.available_at,
        locked_by=row.locked_by,
        locked_until=row.locked_until,
        lease_token=row.lease_token,
        attempt_count=row.attempt_count,
        max_attempts=row.max_attempts,
        last_error=WorkItemError.model_validate(row.last_error)
        if row.last_error is not None
        else None,
        trace_context=(
            TraceContextCarrier.model_validate(row.trace_context)
            if row.trace_context is not None
            else None
        ),
        created_at=row.created_at,
        updated_at=row.updated_at,
        completed_at=row.completed_at,
    )


def stored_attempt(row: InvestigationAttemptRow) -> StoredInvestigationAttempt:
    pricing = (
        ModelPricing(
            input_cost_per_million_usd=row.input_cost_per_million_usd,
            output_cost_per_million_usd=row.output_cost_per_million_usd,
        )
        if row.input_cost_per_million_usd is not None
        and row.output_cost_per_million_usd is not None
        else None
    )
    return StoredInvestigationAttempt(
        id=row.id,
        investigation_run_id=row.investigation_run_id,
        work_item_id=row.work_item_id,
        attempt_number=row.attempt_number,
        status=InvestigationAttemptStatus(row.status),
        worker_id=row.worker_id,
        model_name=row.model_name,
        pricing=pricing,
        usage=ModelUsageTelemetry(
            model_request_count=row.model_request_count,
            usage_complete=row.usage_complete,
            input_tokens=row.input_tokens,
            output_tokens=row.output_tokens,
            total_tokens=row.total_tokens,
            estimated_cost_usd=row.estimated_cost_usd,
        ),
        started_at=row.started_at,
        lease_expires_at=row.lease_expires_at,
        finished_at=row.finished_at,
        duration_ms=row.duration_ms,
        will_retry=row.will_retry,
        error=(
            WorkItemError(error_code=row.error_code, message=row.error_message)
            if row.error_code is not None and row.error_message is not None
            else None
        ),
    )


def stored_evidence_item(row: EvidenceItemRow) -> StoredEvidenceItem:
    return StoredEvidenceItem(
        id=row.id,
        investigation_run_id=row.investigation_run_id,
        evidence_id=row.evidence_key,
        kind=EvidenceKind(row.kind),
        source=row.source,
        summary=row.summary,
        observed_at=row.observed_at,
        attributes=row.attributes,
        content_hash=row.content_hash,
        created_at=row.created_at,
    )


def stored_specialist_report(
    row: SpecialistReportRow,
    *,
    evidence_ids: tuple[str, ...],
) -> StoredSpecialistReport:
    return StoredSpecialistReport(
        id=row.id,
        investigation_run_id=row.investigation_run_id,
        specialist=EvidenceKind(row.specialist),
        summary=row.summary,
        findings=tuple(row.findings),
        evidence_ids=evidence_ids,
        confidence=row.confidence,
        created_at=row.created_at,
    )


def stored_hypothesis_evidence(
    row: HypothesisEvidenceRow,
    *,
    evidence_id: str,
) -> StoredHypothesisEvidence:
    return StoredHypothesisEvidence(
        evidence_item_id=row.evidence_item_id,
        evidence_id=evidence_id,
        relation=EvidenceRelation(row.relation),
        rule_code=row.rule_code,
        rationale=row.rationale,
        created_at=row.created_at,
    )


def stored_hypothesis(
    row: HypothesisRow,
    *,
    evidence_assessments: tuple[StoredHypothesisEvidence, ...],
) -> StoredHypothesis:
    return StoredHypothesis(
        id=row.id,
        investigation_run_id=row.investigation_run_id,
        root_cause=RootCause(row.root_cause),
        statement=row.statement,
        confidence=row.confidence,
        status=HypothesisStatus(row.status),
        challenge_summary=row.challenge_summary,
        rule_version=row.rule_version,
        evidence_assessments=evidence_assessments,
        created_at=row.created_at,
    )
