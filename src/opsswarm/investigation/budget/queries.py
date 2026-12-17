"""从有界预留账本读取预算状态，不推断供应商用量。"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import defer

from opsswarm.investigation.budget.contracts import (
    CallBudgetPolicy,
    CallBudgetSnapshot,
    CallReservationRecord,
)
from opsswarm.investigation.budget.input_diagnostics import InputDiagnostics, diagnose_input
from opsswarm.investigation.budget.model_contracts import (
    ModelAllocation,
    ModelBudgetPolicy,
    ReportedModelUsage,
)
from opsswarm.investigation.budget.model_policy import summarize_model_usage
from opsswarm.investigation.budget.reported_usage import CallUsageDiagnostics, ReportedUsageDetails
from opsswarm.investigation.budget.tables import CallReservationRow, ReportedUsageDetailsRow
from opsswarm.investigation.context.contracts import ContextManifest
from opsswarm.investigation.coordination.contracts import CoordinationModelInput
from opsswarm.investigation.errors import InvestigationRunNotFound
from opsswarm.investigation.loop.contracts import (
    MODEL_INPUT_ADAPTER,
    AnyModelInput,
    CallInteraction,
    EvidenceToolRequest,
)
from opsswarm.investigation.loop.ledger import EVIDENCE_READ_OPERATIONS
from opsswarm.investigation.loop.read_progress import EvidenceReadProgress, diagnose_read_progress
from opsswarm.investigation.persistence.tables import InvestigationRunRow
from opsswarm.investigation.tasks.errors import TaskFactConflict
from opsswarm.investigation.tasks.records import TaskAttemptRecord
from opsswarm.investigation.tasks.tables import AgentTaskAttemptRow

if TYPE_CHECKING:
    from opsswarm.investigation.candidate.contracts import CandidateManifest
    from opsswarm.investigation.human_prepare.contracts import PreparationManifest
    from opsswarm.investigation.reinvestigation_candidate.contracts import ReflowCandidateManifest
    from opsswarm.investigation.reinvestigation_coordination.contracts import ReflowManifest
    from opsswarm.investigation.reinvestigation_execution.contracts import ExecutionManifest
    from opsswarm.investigation.reinvestigation_review.contracts import ReflowReviewManifest
    from opsswarm.investigation.reinvestigation_synthesis.contracts import SynthesisManifest


class CallBudgetQueries:
    def __init__(self, factory: async_sessionmaker[AsyncSession]) -> None:
        self._factory = factory

    async def requires_trusted_read(self, run_id: UUID, call_id: UUID) -> bool:
        async with self._factory() as session:
            operation = await session.scalar(
                select(CallReservationRow.operation).where(
                    CallReservationRow.investigation_run_id == run_id,
                    CallReservationRow.id == call_id,
                )
            )
            return operation in (
                "human_review",
                "evaluate_candidate",
                "coordinate_reinvestigation",
                "synthesize_reinvestigation",
                "evaluate_reinvestigation_candidate",
                "review_reinvestigation",
                "collect_reinvestigation",
                "analyze_reinvestigation",
            )

    async def get_snapshot(self, run_id: UUID) -> CallBudgetSnapshot:
        async with self._factory() as session:
            run = await session.get(InvestigationRunRow, run_id)
            if run is None:
                raise InvestigationRunNotFound(run_id)
            return await read_budget_snapshot(session, run)

    async def get_usage_diagnostics(
        self, run_id: UUID, call_id: UUID
    ) -> CallUsageDiagnostics | None:
        async with self._factory() as session:
            call = CallReservationRow
            result = await session.execute(
                select(call.kind, call.model_allocation, call.model_usage, ReportedUsageDetailsRow)
                .outerjoin(ReportedUsageDetailsRow, ReportedUsageDetailsRow.call_id == call.id)
                .where(call.investigation_run_id == run_id, call.id == call_id)
            )
            row = result.one_or_none()
            if row is None:
                raise TaskFactConflict("call_usage_not_found", "该运行不存在指定调用")
            kind, allocation, reported, details = row
            if kind != "model":
                return None
            estimated = (
                ModelAllocation.model_validate(allocation).estimated_input_tokens
                if allocation is not None
                else None
            )
            usage = ReportedModelUsage.model_validate(reported) if reported is not None else None
            return CallUsageDiagnostics(
                usage=usage,
                details=(
                    ReportedUsageDetails.model_validate(details, from_attributes=True)
                    if details is not None
                    else None
                ),
                estimated_input_tokens=estimated,
                reported_input_minus_estimate=(
                    usage.input_tokens - estimated
                    if usage is not None and estimated is not None
                    else None
                ),
            )

    async def get_evidence_read_progress(self, run_id: UUID) -> EvidenceReadProgress:
        async with self._factory() as session:
            await session.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            )
            run = await session.get(InvestigationRunRow, run_id)
            if run is None:
                raise InvestigationRunNotFound(run_id)
            snapshot = await read_budget_snapshot(session, run)
            read_ids = [
                call.id for call in snapshot.calls if call.operation in EVIDENCE_READ_OPERATIONS
            ]
            interactions: dict[UUID, tuple[EvidenceToolRequest | None, object]] = {}
            source_inputs: dict[UUID, object] = {}
            if read_ids:
                rows = await session.execute(
                    select(
                        CallReservationRow.id,
                        CallReservationRow.tool_request,
                        CallReservationRow.call_result,
                    ).where(
                        CallReservationRow.investigation_run_id == run_id,
                        CallReservationRow.id.in_(read_ids),
                    )
                )
                source_ids: set[UUID] = set()
                for call_id, raw_request, result in rows:
                    try:
                        tool_request = EvidenceToolRequest.model_validate(raw_request)
                    except ValueError:
                        interactions[call_id] = (None, result)
                    else:
                        interactions[call_id] = (tool_request, result)
                        source_ids.add(tool_request.source_call_id)
                if source_ids:
                    inputs = await session.execute(
                        select(CallReservationRow.id, CallReservationRow.model_input).where(
                            CallReservationRow.investigation_run_id == run_id,
                            CallReservationRow.id.in_(source_ids),
                        )
                    )
                    source_inputs = {call_id: payload for call_id, payload in inputs}
            attempts = await session.scalars(
                select(AgentTaskAttemptRow).where(
                    AgentTaskAttemptRow.investigation_run_id == run_id
                )
            )
            return diagnose_read_progress(
                snapshot,
                interactions,
                source_inputs,
                tuple(
                    TaskAttemptRecord.model_validate(row, from_attributes=True) for row in attempts
                ),
            )

    async def get_model_input(self, run_id: UUID, call_id: UUID) -> AnyModelInput | None:
        async with self._factory() as session:
            run = await session.get(InvestigationRunRow, run_id)
            if run is None:
                raise InvestigationRunNotFound(run_id)
            row = await session.scalar(
                select(CallReservationRow).where(
                    CallReservationRow.investigation_run_id == run_id,
                    CallReservationRow.id == call_id,
                )
            )
            if row is None:
                raise TaskFactConflict("model_input_not_found", "该运行不存在指定调用")
            await _validate_experience_context(session, run, row)
            return (
                MODEL_INPUT_ADAPTER.validate_python(row.model_input)
                if row.model_input is not None
                else None
            )

    async def get_input_diagnostics(self, run_id: UUID, call_id: UUID) -> InputDiagnostics | None:
        """按原运行预算解释已存输入，不重建新输入、不创建预留或更改账本。"""

        async with self._factory() as session:
            run = await session.get(InvestigationRunRow, run_id)
            if run is None:
                raise InvestigationRunNotFound(run_id)
            row = await session.scalar(
                select(CallReservationRow).where(
                    CallReservationRow.investigation_run_id == run_id,
                    CallReservationRow.id == call_id,
                )
            )
            if row is None:
                raise TaskFactConflict("model_input_not_found", "该运行不存在指定调用")
            await _validate_experience_context(session, run, row)
            if row.model_input is None:
                return None
            try:
                inputs = MODEL_INPUT_ADAPTER.validate_python(row.model_input)
                policy = ModelBudgetPolicy.model_validate(run.model_budget)
                allocation = ModelAllocation.model_validate(row.model_allocation)
                diagnostics = diagnose_input(policy, inputs)
            except ValueError:
                raise TaskFactConflict(
                    "model_input_diagnostics_corrupt", "调用输入或原预算无法校验"
                ) from None
            if (
                diagnostics.input_sha256 != allocation.input_sha256
                or diagnostics.input_bytes != allocation.input_bytes
                or diagnostics.estimated_input_tokens != allocation.estimated_input_tokens
                or diagnostics.output_token_limit != allocation.output_token_limit
            ):
                raise TaskFactConflict("model_input_diagnostics_corrupt", "调用输入与原分配不一致")
            return diagnostics

    async def get_interaction(self, run_id: UUID, call_id: UUID) -> CallInteraction:
        async with self._factory() as session:
            run = await session.get(InvestigationRunRow, run_id)
            if run is None:
                raise InvestigationRunNotFound(run_id)
            row = await session.scalar(
                select(CallReservationRow).where(
                    CallReservationRow.investigation_run_id == run_id,
                    CallReservationRow.id == call_id,
                )
            )
            if row is None:
                raise TaskFactConflict("call_interaction_not_found", "该运行不存在指定调用")
            if row.operation == "evaluate_reinvestigation_candidate":
                await _reflow_candidate_manifest(session, run, row)
            if row.operation == "review_reinvestigation":
                await _reflow_review_manifest(session, run, row)
            if row.operation == "synthesize_reinvestigation":
                await _synthesis_manifest(session, run, row)
            if row.operation in ("collect_reinvestigation", "analyze_reinvestigation"):
                await _execution_manifest(session, run, row)
            if row.operation == "coordinate_reinvestigation":
                await _reflow_manifest(session, run, row)
            if row.operation == "evaluate_candidate":
                await _candidate_manifest(session, run, row)
            if row.operation == "human_review":
                await _human_review_manifest(session, run, row)
            return CallInteraction.model_validate(
                {
                    "investigation_run_id": run_id,
                    "call_id": call_id,
                    "tool_request": row.tool_request,
                    "result": row.call_result,
                }
            )

    async def get_context_manifest(
        self, run_id: UUID, call_id: UUID
    ) -> (
        ContextManifest
        | PreparationManifest
        | CandidateManifest
        | ReflowManifest
        | ExecutionManifest
        | SynthesisManifest
        | ReflowCandidateManifest
        | ReflowReviewManifest
        | None
    ):
        async with self._factory() as session:
            run = await session.get(InvestigationRunRow, run_id)
            if run is None:
                raise InvestigationRunNotFound(run_id)
            row = await session.scalar(
                select(CallReservationRow).where(
                    CallReservationRow.investigation_run_id == run_id,
                    CallReservationRow.id == call_id,
                )
            )
            if row is None:
                raise TaskFactConflict("context_manifest_not_found", "该运行不存在指定调用")
            await _validate_experience_context(session, run, row)
            if row.context_manifest is None:
                return None
            if row.operation in ("collect_reinvestigation", "analyze_reinvestigation"):
                return await _execution_manifest(session, run, row)
            if row.operation == "evaluate_reinvestigation_candidate":
                return await _reflow_candidate_manifest(session, run, row)
            if row.operation == "review_reinvestigation":
                return await _reflow_review_manifest(session, run, row)
            if row.operation == "synthesize_reinvestigation":
                return await _synthesis_manifest(session, run, row)
            if row.operation == "coordinate_reinvestigation":
                return await _reflow_manifest(session, run, row)
            if row.operation == "evaluate_candidate":
                return await _candidate_manifest(session, run, row)
            if row.operation == "human_review":
                return await _human_review_manifest(session, run, row)
            manifest = ContextManifest.model_validate(row.context_manifest)
            if (
                manifest.investigation_run_id != run_id
                or manifest.task_id != row.task_id
                or manifest.allocation.model_dump(mode="json") != row.model_allocation
            ):
                raise TaskFactConflict("context_manifest_corrupt", "上下文清单与调用记录不一致")
            return manifest


async def _validate_experience_context(
    session: AsyncSession, run: InvestigationRunRow, row: CallReservationRow
) -> None:
    if row.operation == "evaluate_reinvestigation_candidate":
        await _reflow_candidate_manifest(session, run, row)
        return
    if row.operation == "review_reinvestigation":
        await _reflow_review_manifest(session, run, row)
        return
    if row.operation == "synthesize_reinvestigation":
        await _synthesis_manifest(session, run, row)
        return
    if row.operation in ("collect_reinvestigation", "analyze_reinvestigation"):
        await _execution_manifest(session, run, row)
        return
    if row.operation == "coordinate_reinvestigation":
        await _reflow_manifest(session, run, row)
        return
    if row.operation == "evaluate_candidate":
        await _candidate_manifest(session, run, row)
        return
    if row.operation == "human_review":
        await _human_review_manifest(session, run, row)
        return
    if row.operation != "coordinate" or run.coordination_experience_policy_version is None:
        return
    # 历史调用查询也复核冻结工件，但不要求调用成功，失败预留同样是审计事实。
    from opsswarm.investigation.coordination.context import validate_coordination_context

    try:
        model_input = CoordinationModelInput.model_validate(row.model_input)
        manifest = ContextManifest.model_validate(row.context_manifest)
    except ValueError as error:
        raise TaskFactConflict(
            "experience_context_call_conflict", "协调经验调用审计不完整"
        ) from error
    if manifest.allocation.model_dump(mode="json") != row.model_allocation:
        raise TaskFactConflict("experience_context_call_conflict", "协调经验预算分配不一致")
    await validate_coordination_context(session, run, model_input, manifest)


async def read_budget_snapshot(
    session: AsyncSession, run: InvestigationRunRow, *, through_sequence: int | None = None
) -> CallBudgetSnapshot:
    """在调用方事务中读取原账本，准备诊断不创建第二套额度。"""
    policy = (
        CallBudgetPolicy.model_validate(run.call_budget) if run.call_budget is not None else None
    )
    model_policy = ModelBudgetPolicy.model_validate(run.model_budget) if run.model_budget else None
    query = (
        select(CallReservationRow)
        .options(
            defer(CallReservationRow.model_input),
            defer(CallReservationRow.context_manifest),
            defer(CallReservationRow.tool_request),
            defer(CallReservationRow.call_result),
        )
        .where(CallReservationRow.investigation_run_id == run.id)
        .order_by(CallReservationRow.sequence)
    )
    if through_sequence is not None:
        query = query.where(CallReservationRow.sequence <= through_sequence)
    rows = list(await session.scalars(query))
    return CallBudgetSnapshot(
        investigation_run_id=run.id,
        policy=policy,
        started_at=run.started_at,
        deadline=run.started_at + timedelta(seconds=policy.max_duration_seconds)
        if policy and run.started_at
        else None,
        reserved_model_calls=sum(r.kind == "model" for r in rows) if policy else None,
        reserved_tool_calls=sum(r.kind == "tool" for r in rows) if policy else None,
        calls=tuple(CallReservationRecord.model_validate(r, from_attributes=True) for r in rows),
        model_budget=model_policy,
        model_usage=summarize_model_usage(
            model_policy,
            [
                (
                    ModelAllocation.model_validate(r.model_allocation),
                    ReportedModelUsage.model_validate(r.model_usage) if r.model_usage else None,
                )
                for r in rows
                if r.kind == "model"
            ],
        )
        if model_policy
        else None,
    )


async def _human_review_manifest(
    session: AsyncSession, run: InvestigationRunRow, row: CallReservationRow
) -> PreparationManifest:
    from opsswarm.investigation.human_review.queries import job_source
    from opsswarm.investigation.human_review.store import utc_now
    from opsswarm.investigation.human_review.tables import HumanReviewAttemptRow, HumanReviewJobRow

    attempt = (
        await session.get(HumanReviewAttemptRow, row.human_review_attempt_id)
        if row.human_review_attempt_id
        else None
    )
    job = await session.get(HumanReviewJobRow, attempt.job_id) if attempt else None
    if job is None:
        raise TaskFactConflict("human_review_context_invalid", "重评调用缺少真实阶段身份")
    source, artifact, _ = await job_source(session, job, run, clock=utc_now)
    prepared = artifact.prepared_input
    if (
        row.investigation_run_id != run.id
        or row.investigation_attempt_id != source.handoff.investigation_attempt_id
        or prepared.model_input is None
        or prepared.allocation is None
        or row.model_input != prepared.model_input.model_dump(mode="json")
        or row.context_manifest != prepared.manifest.model_dump(mode="json")
        or row.model_allocation != prepared.allocation.model_dump(mode="json")
    ):
        raise TaskFactConflict("human_review_context_invalid", "重评调用不匹配完整准备材料")
    return prepared.manifest


async def _candidate_manifest(
    session: AsyncSession, run: InvestigationRunRow, row: CallReservationRow
) -> CandidateManifest:
    from opsswarm.investigation.candidate.queries import job_source
    from opsswarm.investigation.candidate.store import utc_now
    from opsswarm.investigation.candidate.tables import CandidateAttemptRow, CandidateJobRow

    attempt = (
        await session.get(CandidateAttemptRow, row.candidate_attempt_id)
        if row.candidate_attempt_id
        else None
    )
    job = await session.get(CandidateJobRow, attempt.job_id) if attempt else None
    if job is None:
        raise TaskFactConflict("candidate_context_invalid", "候选调用缺少真实阶段身份")
    source, packet, _ = await job_source(session, job, run, clock=utc_now)
    if (
        row.investigation_run_id != run.id
        or row.investigation_attempt_id != source.handoff.investigation_attempt_id
        or row.model_input != packet.model_input.model_dump(mode="json")
        or row.model_allocation != packet.allocation.model_dump(mode="json")
        or row.context_manifest != packet.manifest.model_dump(mode="json")
    ):
        raise TaskFactConflict("candidate_context_invalid", "候选调用不匹配完整冻结输入")
    return packet.manifest


async def _reflow_manifest(
    session: AsyncSession, run: InvestigationRunRow, row: CallReservationRow
) -> ReflowManifest:
    from opsswarm.execution.release.observer import utc_now
    from opsswarm.investigation.reinvestigation_coordination.queries import (
        frozen_packet,
        validate_call_binding,
    )
    from opsswarm.investigation.reinvestigation_coordination.tables import (
        ReflowAttemptRow,
        ReflowJobRow,
    )

    owner = (
        await session.get(ReflowAttemptRow, row.reinvestigation_attempt_id)
        if row.reinvestigation_attempt_id
        else None
    )
    job = await session.get(ReflowJobRow, owner.job_id) if owner else None
    if job is None:
        raise TaskFactConflict("reflow_context_invalid", "回流调用缺少真实阶段归属")
    source, packet = await frozen_packet(session, run, job, clock=utc_now)
    await validate_call_binding(session, job, row, source=source, packet=packet)
    return packet.manifest


async def _execution_manifest(
    session: AsyncSession, run: InvestigationRunRow, row: CallReservationRow
) -> ExecutionManifest | None:
    from opsswarm.execution.release.observer import utc_now
    from opsswarm.investigation.reinvestigation_execution.source import load_source, validate_work
    from opsswarm.investigation.reinvestigation_execution.tables import ExecutionWorkRow
    from opsswarm.investigation.reinvestigation_execution.validation import (
        validate_call,
        validated_packet,
    )

    work = await session.get(ExecutionWorkRow, row.reflow_task_id) if row.reflow_task_id else None
    if work is None or work.investigation_run_id != run.id:
        raise TaskFactConflict("execution_context_invalid", "专业调用缺少真实独立任务")
    source = await load_source(session, run, work.task_id, clock=utc_now)
    validate_work(work, source)
    await validate_call(session, work, row, source, row.operation)
    if row.operation == "collect_reinvestigation":
        return None
    packet = await validated_packet(session, work, source)
    if packet is None:
        raise TaskFactConflict("execution_context_invalid", "专业模型调用缺少冻结输入")
    return packet.manifest


async def _synthesis_manifest(
    session: AsyncSession, run: InvestigationRunRow, row: CallReservationRow
) -> SynthesisManifest:
    from opsswarm.execution.release.observer import utc_now
    from opsswarm.investigation.reinvestigation_synthesis.queries import (
        frozen_packet,
        validate_call_binding,
    )
    from opsswarm.investigation.reinvestigation_synthesis.tables import SynthesisJobRow

    job = await session.get(SynthesisJobRow, run.id)
    if job is None:
        raise TaskFactConflict("synthesis_context_invalid", "综合调用缺少独立阶段")
    source, packet = await frozen_packet(session, run, job, clock=utc_now)
    await validate_call_binding(session, job, row, source=source, packet=packet)
    return packet.manifest


async def _reflow_review_manifest(
    session: AsyncSession, run: InvestigationRunRow, row: CallReservationRow
) -> ReflowReviewManifest:
    from opsswarm.execution.release.observer import utc_now
    from opsswarm.investigation.reinvestigation_review.queries import (
        frozen_packet,
        validate_call_binding,
    )
    from opsswarm.investigation.reinvestigation_review.tables import ReflowReviewJobRow

    job = await session.get(ReflowReviewJobRow, run.id)
    if job is None:
        raise TaskFactConflict("reflow_review_context_invalid", "审查调用缺少独立阶段")
    source, packet = await frozen_packet(session, run, job, clock=utc_now)
    await validate_call_binding(session, job, row, source=source, packet=packet)
    return packet.manifest


async def _reflow_candidate_manifest(
    session: AsyncSession, run: InvestigationRunRow, row: CallReservationRow
) -> ReflowCandidateManifest:
    from opsswarm.execution.release.observer import utc_now
    from opsswarm.investigation.reinvestigation_candidate.queries import (
        frozen_packet,
        validate_call_binding,
    )
    from opsswarm.investigation.reinvestigation_candidate.tables import ReflowCandidateJobRow

    job = await session.get(ReflowCandidateJobRow, run.id)
    if job is None:
        raise TaskFactConflict("reflow_candidate_context_invalid", "候选调用缺少独立阶段")
    source, packet = await frozen_packet(session, run, job, clock=utc_now)
    await validate_call_binding(session, job, row, source=source, packet=packet)
    return packet.manifest
