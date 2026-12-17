"""从同一只读快照导出调查技术轨迹和已知缺口。"""

from collections import Counter
from datetime import datetime
from typing import Literal, cast
from uuid import UUID

from sqlalchemy import func, literal, select, text, union_all
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from opsswarm.investigation.attempts import InvestigationAttemptStatus
from opsswarm.investigation.budget.contracts import CallBudgetSnapshot, CallOperation
from opsswarm.investigation.budget.model_assembly import ModelAssembly
from opsswarm.investigation.budget.queries import read_budget_snapshot
from opsswarm.investigation.budget.tables import CallReservationRow
from opsswarm.investigation.candidate.tables import CandidateAttemptRow
from opsswarm.investigation.context.alert_title import AlertTitleAudit, AlertTitleView
from opsswarm.investigation.errors import InvestigationRunNotFound
from opsswarm.investigation.handoff.contracts import TerminalHandoffRecord
from opsswarm.investigation.handoff.tables import InvestigationTerminalHandoffRow
from opsswarm.investigation.human_prepare.tables import (
    HumanPreparationAttemptRow,
    HumanPreparationJobRow,
)
from opsswarm.investigation.human_review.tables import HumanReviewAttemptRow
from opsswarm.investigation.loop.ledger import READ_OPERATIONS
from opsswarm.investigation.models import InvestigationRunStatus
from opsswarm.investigation.persistence.tables import (
    EvidenceItemRow,
    InvestigationAttemptRow,
    InvestigationRunRow,
)
from opsswarm.investigation.reinvestigation_candidate.tables import ReflowCandidateAttemptRow
from opsswarm.investigation.reinvestigation_coordination.tables import ReflowAttemptRow
from opsswarm.investigation.reinvestigation_execution.tables import (
    ExecutionAttemptRow,
    ExecutionEvidenceRow,
)
from opsswarm.investigation.reinvestigation_review.tables import ReflowReviewAttemptRow
from opsswarm.investigation.reinvestigation_synthesis.tables import SynthesisAttemptRow
from opsswarm.investigation.tasks.artifact_tables import AgentTaskResultRow
from opsswarm.investigation.tasks.contracts import RoundStatus, TaskModel, TaskStatus
from opsswarm.investigation.tasks.evidence_tables import AgentTaskEvidenceRow
from opsswarm.investigation.tasks.tables import (
    AgentTaskAttemptRow,
    AgentTaskRow,
    InvestigationRoundRow,
)
from opsswarm.investigation.workflow_versions import LIVE_DYNAMIC_INVESTIGATION_GRAPH_VERSION
from opsswarm.investigation.working_summary.tables import AgentTaskWorkingSummaryRow

AttemptScope = Literal[
    "investigation",
    "specialist",
    "human_preparation",
    "human_review",
    "candidate",
    "reflow_coordination",
    "reflow_execution",
    "reflow_synthesis",
    "reflow_review",
    "reflow_candidate",
]


class TechnicalAttempt(TaskModel):
    id: UUID
    scope: AttemptScope
    parent_attempt_id: UUID | None
    task_id: UUID | None
    attempt_number: int
    status: InvestigationAttemptStatus
    started_at: datetime
    finished_at: datetime | None
    error_code: str | None
    will_retry: bool | None


class TechnicalTask(TaskModel):
    id: UUID
    round_id: UUID
    status: TaskStatus
    attempt_count: int
    result_present: bool
    working_summary_version: str | None


class TechnicalRound(TaskModel):
    id: UUID
    round_number: int
    status: RoundStatus


class CallMaterials(TaskModel):
    call_id: UUID
    input_present: bool
    context_manifest_version: str | None
    tool_request_present: bool
    result_present: bool
    model_assembly: ModelAssembly | None = None


class EvidenceReference(TaskModel):
    scope: Literal["investigation", "reinvestigation"]
    task_id: UUID
    attempt_id: UUID
    call_id: UUID
    version: str
    sha256: str


class TraceIssue(TaskModel):
    code: str
    reference_id: UUID | None = None


class InvestigationTechnicalTrace(TaskModel):
    version: Literal["investigation-technical-trace-v1"] = "investigation-technical-trace-v1"
    investigation_run_id: UUID
    run_status: InvestigationRunStatus
    graph_version: str | None
    run_error_code: str | None
    alert_title_projection: AlertTitleAudit | None = None
    integrity: Literal["complete", "partial", "missing"]
    issues: tuple[TraceIssue, ...]
    budget: CallBudgetSnapshot
    call_materials: tuple[CallMaterials, ...]
    attempts: tuple[TechnicalAttempt, ...]
    rounds: tuple[TechnicalRound, ...]
    tasks: tuple[TechnicalTask, ...]
    evidence: tuple[EvidenceReference, ...]
    legacy_evidence_count: int
    terminal_handoff: TerminalHandoffRecord | None


async def _continuation_attempts(
    session: AsyncSession, run_id: UUID
) -> tuple[TechnicalAttempt, ...]:
    sources = (
        ("human_review", HumanReviewAttemptRow),
        ("candidate", CandidateAttemptRow),
        ("reflow_coordination", ReflowAttemptRow),
        ("reflow_execution", ExecutionAttemptRow),
        ("reflow_synthesis", SynthesisAttemptRow),
        ("reflow_review", ReflowReviewAttemptRow),
        ("reflow_candidate", ReflowCandidateAttemptRow),
    )
    selections = [
        select(
            literal(scope).label("scope"),
            row.id,
            row.number,
            row.status,
            row.started_at,
            row.finished_at,
            row.error_code,
        ).where(row.investigation_run_id == run_id)
        for scope, row in sources
    ]
    prep = HumanPreparationAttemptRow
    selections.append(
        select(
            literal("human_preparation").label("scope"),
            prep.id,
            prep.number,
            prep.status,
            prep.started_at,
            prep.finished_at,
            prep.error_code,
        )
        .join(HumanPreparationJobRow, HumanPreparationJobRow.id == prep.job_id)
        .where(HumanPreparationJobRow.investigation_run_id == run_id)
    )
    rows = await session.execute(union_all(*selections).order_by("started_at", "scope", "id"))
    return tuple(
        TechnicalAttempt(
            id=ident,
            scope=cast(AttemptScope, scope),
            parent_attempt_id=None,
            task_id=None,
            attempt_number=number,
            status=InvestigationAttemptStatus(status),
            started_at=started,
            finished_at=finished,
            error_code=code,
            will_retry=None,
        )
        for scope, ident, number, status, started, finished, code in rows
    )


async def _attempts(session: AsyncSession, run_id: UUID) -> tuple[TechnicalAttempt, ...]:
    parent = InvestigationAttemptRow
    child = AgentTaskAttemptRow
    parents = await session.scalars(
        select(parent).where(parent.investigation_run_id == run_id).order_by(parent.attempt_number)
    )
    children = await session.execute(
        select(
            child.id,
            child.investigation_attempt_id,
            child.task_id,
            child.attempt_number,
            child.status,
            child.started_at,
            child.finished_at,
            child.outcome["error_code"].as_string(),
        )
        .where(child.investigation_run_id == run_id)
        .order_by(child.started_at, child.task_id, child.attempt_number)
    )
    return (
        *(
            TechnicalAttempt(
                id=row.id,
                scope="investigation",
                parent_attempt_id=None,
                task_id=None,
                attempt_number=row.attempt_number,
                status=InvestigationAttemptStatus(row.status),
                started_at=row.started_at,
                finished_at=row.finished_at,
                error_code=row.error_code,
                will_retry=row.will_retry,
            )
            for row in parents
        ),
        *(
            TechnicalAttempt(
                id=ident,
                scope="specialist",
                parent_attempt_id=parent_id,
                task_id=task_id,
                attempt_number=number,
                status=InvestigationAttemptStatus(status),
                started_at=started,
                finished_at=finished,
                error_code=error_code,
                will_retry=None,
            )
            for ident, parent_id, task_id, number, status, started, finished, error_code in children
        ),
        *await _continuation_attempts(session, run_id),
    )


async def _tasks(session: AsyncSession, run_id: UUID) -> tuple[TechnicalTask, ...]:
    tasks = AgentTaskRow
    summary = AgentTaskWorkingSummaryRow
    result = AgentTaskResultRow
    rows = await session.execute(
        select(
            tasks.id,
            tasks.round_id,
            tasks.status,
            tasks.attempt_count,
            result.task_id.is_not(None),
            summary.version,
        )
        .outerjoin(result, result.task_id == tasks.id)
        .outerjoin(summary, summary.task_id == tasks.id)
        .where(tasks.investigation_run_id == run_id)
        .order_by(tasks.created_at, tasks.id)
    )
    return tuple(
        TechnicalTask(
            id=ident,
            round_id=round_id,
            status=TaskStatus(status),
            attempt_count=attempt_count,
            result_present=has_result,
            working_summary_version=version,
        )
        for ident, round_id, status, attempt_count, has_result, version in rows
    )


async def _materials(session: AsyncSession, run_id: UUID) -> tuple[CallMaterials, ...]:
    call = CallReservationRow
    rows = await session.execute(
        select(
            call.id,
            call.model_input.is_not(None),
            call.context_manifest["version"].as_string(),
            call.tool_request.is_not(None),
            call.call_result.is_not(None),
            call.model_assembly,
        )
        .where(call.investigation_run_id == run_id)
        .order_by(call.sequence)
    )
    return tuple(
        CallMaterials(
            call_id=ident,
            input_present=has_input,
            context_manifest_version=version,
            tool_request_present=has_request,
            result_present=has_result,
            model_assembly=ModelAssembly.model_validate(assembly) if assembly is not None else None,
        )
        for ident, has_input, version, has_request, has_result, assembly in rows
    )


async def _evidence(session: AsyncSession, run_id: UUID) -> tuple[EvidenceReference, ...]:
    source = AgentTaskEvidenceRow
    reflow = ExecutionEvidenceRow
    originals = await session.execute(
        select(
            source.task_id,
            source.attempt_id,
            source.call_id,
            source.snapshot["version"].as_string(),
            source.content_sha256,
        )
        .where(source.investigation_run_id == run_id)
        .order_by(source.task_id)
    )
    rechecks = await session.execute(
        select(
            reflow.task_id,
            reflow.attempt_id,
            reflow.call_id,
            reflow.snapshot["version"].as_string(),
            reflow.snapshot_sha256,
        )
        .where(reflow.investigation_run_id == run_id)
        .order_by(reflow.task_id)
    )
    return (
        *(
            EvidenceReference(
                scope="investigation",
                task_id=task_id,
                attempt_id=attempt_id,
                call_id=call_id,
                version=version,
                sha256=digest,
            )
            for task_id, attempt_id, call_id, version, digest in originals
        ),
        *(
            EvidenceReference(
                scope="reinvestigation",
                task_id=task_id,
                attempt_id=attempt_id,
                call_id=call_id,
                version=version,
                sha256=digest,
            )
            for task_id, attempt_id, call_id, version, digest in rechecks
        ),
    )


_COLLECTIONS = frozenset(
    {
        CallOperation.QUERY_LOGS,
        CallOperation.QUERY_METRICS,
        CallOperation.LIST_CHANGES,
        CallOperation.COLLECT_REINVESTIGATION,
    }
)


def _issues(
    run: InvestigationRunRow,
    budget: CallBudgetSnapshot,
    materials: tuple[CallMaterials, ...],
    attempts: tuple[TechnicalAttempt, ...],
    rounds: tuple[TechnicalRound, ...],
    tasks: tuple[TechnicalTask, ...],
    evidence: tuple[EvidenceReference, ...],
    handoff: TerminalHandoffRecord | None,
) -> tuple[TraceIssue, ...]:
    issues: list[TraceIssue] = []
    live = run.graph_version == LIVE_DYNAMIC_INVESTIGATION_GRAPH_VERSION
    if run.status in ("queued", "running"):
        issues.append(TraceIssue(code="run_in_progress"))
    if budget.policy is None or budget.model_budget is None:
        issues.append(TraceIssue(code="budget_not_recorded"))
    if not any(attempt.scope == "investigation" for attempt in attempts):
        issues.append(TraceIssue(code="parent_attempt_not_recorded"))
    if live and handoff is None and run.status in ("await_human", "await_candidate", "settled"):
        issues.append(TraceIssue(code="handoff_not_recorded"))

    for attempt in attempts:
        if attempt.status in ("running", "lease_expired"):
            issues.append(TraceIssue(code=f"attempt_{attempt.status}", reference_id=attempt.id))
    for round_ in rounds:
        if round_.status is RoundStatus.RUNNING:
            issues.append(TraceIssue(code="round_running", reference_id=round_.id))

    call_materials = {item.call_id: item for item in materials}
    evidence_calls = {item.call_id for item in evidence}
    evidence_tasks = {item.task_id for item in evidence if item.scope == "investigation"}
    logged_attempts = Counter(attempt.task_id for attempt in attempts)
    if any(call.sequence != index for index, call in enumerate(budget.calls, 1)):
        issues.append(TraceIssue(code="call_sequence_gap"))
    for call in budget.calls:
        material = call_materials[call.id]
        if call.status in ("reserved", "unknown"):
            issues.append(TraceIssue(code=f"call_{call.status}", reference_id=call.id))
        if call.kind == "model":
            if not material.input_present:
                issues.append(TraceIssue(code="model_input_not_recorded", reference_id=call.id))
            if live and material.context_manifest_version is None:
                issues.append(
                    TraceIssue(code="context_manifest_not_recorded", reference_id=call.id)
                )
        if call.operation in READ_OPERATIONS and not material.tool_request_present:
            issues.append(TraceIssue(code="tool_request_not_recorded", reference_id=call.id))
        if call.status == "succeeded":
            if not material.result_present and (
                (live and call.kind == "model") or call.operation in READ_OPERATIONS
            ):
                issues.append(TraceIssue(code="call_result_not_recorded", reference_id=call.id))
            if live and call.operation in _COLLECTIONS and call.id not in evidence_calls:
                issues.append(TraceIssue(code="evidence_not_recorded", reference_id=call.id))
    for task in tasks:
        if task.attempt_count != logged_attempts[task.id]:
            issues.append(TraceIssue(code="task_attempts_not_recorded", reference_id=task.id))
        if task.status is TaskStatus.SUCCEEDED:
            if not task.result_present:
                issues.append(TraceIssue(code="task_result_not_recorded", reference_id=task.id))
            if live and task.id not in evidence_tasks:
                issues.append(TraceIssue(code="evidence_not_recorded", reference_id=task.id))
            if run.working_summary_policy_version and task.working_summary_version is None:
                issues.append(TraceIssue(code="working_summary_not_recorded", reference_id=task.id))
    return tuple(issues)


async def read_technical_trace(
    factory: async_sessionmaker[AsyncSession], run_id: UUID
) -> InvestigationTechnicalTrace:
    async with factory() as session:
        await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        run = await session.get(InvestigationRunRow, run_id)
        if run is None:
            raise InvestigationRunNotFound(run_id)
        budget = await read_budget_snapshot(session, run)
        attempts = await _attempts(session, run_id)
        tasks = await _tasks(session, run_id)
        materials = await _materials(session, run_id)
        evidence = await _evidence(session, run_id)
        rounds = tuple(
            TechnicalRound.model_validate(row, from_attributes=True)
            for row in await session.scalars(
                select(InvestigationRoundRow)
                .where(InvestigationRoundRow.investigation_run_id == run_id)
                .order_by(InvestigationRoundRow.round_number)
            )
        )
        legacy_count = await session.scalar(
            select(func.count())
            .select_from(EvidenceItemRow)
            .where(EvidenceItemRow.investigation_run_id == run_id)
        )
        handoff_row = await session.scalar(
            select(InvestigationTerminalHandoffRow).where(
                InvestigationTerminalHandoffRow.investigation_run_id == run_id
            )
        )
        handoff = (
            TerminalHandoffRecord.model_validate(handoff_row, from_attributes=True)
            if handoff_row is not None
            else None
        )
        issues = _issues(run, budget, materials, attempts, rounds, tasks, evidence, handoff)
        any_records = any((attempts, tasks, rounds, budget.calls, evidence, legacy_count, handoff))
        return InvestigationTechnicalTrace(
            investigation_run_id=run_id,
            graph_version=run.graph_version,
            run_status=InvestigationRunStatus(run.status),
            run_error_code=run.last_error.get("error_code") if run.last_error else None,
            alert_title_projection=(
                AlertTitleView.model_validate(run.alert_title_view).audit()
                if run.alert_title_view is not None
                else None
            ),
            integrity=("partial" if issues else "complete") if any_records else "missing",
            issues=issues,
            budget=budget,
            call_materials=materials,
            attempts=attempts,
            rounds=rounds,
            tasks=tasks,
            evidence=evidence,
            legacy_evidence_count=legacy_count or 0,
            terminal_handoff=handoff,
        )
