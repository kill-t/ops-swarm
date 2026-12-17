"""首轮独立审查断连后的持久事实读回。"""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from opsswarm.investigation.attempts import InvestigationAttemptStatus
from opsswarm.investigation.budget.contracts import CallOperation, CallReservationRecord
from opsswarm.investigation.budget.model_contracts import ReportedModelUsage
from opsswarm.investigation.budget.queries import read_budget_snapshot
from opsswarm.investigation.budget.tables import CallReservationRow
from opsswarm.investigation.context.contracts import ContextManifest, ContextMaterial
from opsswarm.investigation.errors import InvestigationRunNotFound
from opsswarm.investigation.handoff.contracts import TerminalDestination
from opsswarm.investigation.handoff.persistence import validated_handoff
from opsswarm.investigation.handoff.tables import InvestigationTerminalHandoffRow
from opsswarm.investigation.models import InvestigationRunStatus
from opsswarm.investigation.persistence.tables import InvestigationAttemptRow, InvestigationRunRow
from opsswarm.investigation.review.reads import ReviewEvidenceReads, read_review_evidence
from opsswarm.investigation.review.tables import InvestigationHypothesisReviewRow
from opsswarm.investigation.review_routing.tables import InvestigationHypothesisReviewRouteRow
from opsswarm.investigation.tasks.contracts import TaskModel
from opsswarm.investigation.tasks.errors import TaskFactConflict


class RecoveryAttempt(TaskModel):
    id: UUID
    attempt_number: int
    status: InvestigationAttemptStatus
    started_at: datetime
    finished_at: datetime | None
    error_code: str | None
    will_retry: bool | None


class RecoveryReviewCall(TaskModel):
    id: UUID
    investigation_attempt_id: UUID
    sequence: int
    status: Literal["reserved", "succeeded", "failed", "unknown"]
    reserved_at: datetime
    finished_at: datetime | None
    error_code: str | None
    model_usage: ReportedModelUsage | None
    same_input_as_disconnect: bool | None


class RecoveryRunHandoff(TaskModel):
    id: UUID
    investigation_attempt_id: UUID
    source_review_id: UUID | None
    destination: TerminalDestination
    created_at: datetime


class ReviewRecoveryTrace(TaskModel):
    investigation_run_id: UUID
    run_status: InvestigationRunStatus
    deadline: datetime | None
    reserved_model_calls: int | None
    reserved_tool_calls: int | None
    attempts: tuple[RecoveryAttempt, ...]
    review_calls: tuple[RecoveryReviewCall, ...]
    recovered_review_call_id: UUID | None
    same_evidence_sources: bool | None
    evidence_reads: ReviewEvidenceReads | None
    run_handoff: RecoveryRunHandoff | None


def _review_call(
    call: CallReservationRecord, disconnected: CallReservationRecord
) -> RecoveryReviewCall:
    same_input = None
    if call.id != disconnected.id and call.model_allocation and disconnected.model_allocation:
        same_input = (
            call.model_allocation.input_sha256 == disconnected.model_allocation.input_sha256
        )
    return RecoveryReviewCall(
        id=call.id,
        investigation_attempt_id=call.investigation_attempt_id,
        sequence=call.sequence,
        status=call.status,
        reserved_at=call.reserved_at,
        finished_at=call.finished_at,
        error_code=call.error_code,
        model_usage=call.model_usage,
        same_input_as_disconnect=same_input,
    )


async def _same_evidence_sources(
    session: AsyncSession, run_id: UUID, disconnected_id: UUID, recovered_id: UUID
) -> bool | None:
    rows = await session.execute(
        select(CallReservationRow.id, CallReservationRow.context_manifest).where(
            CallReservationRow.investigation_run_id == run_id,
            CallReservationRow.id.in_((disconnected_id, recovered_id)),
        )
    )
    sources: dict[UUID, tuple[ContextMaterial, ...]] = {}
    for call_id, raw_manifest in rows:
        if raw_manifest is None:
            return None
        try:
            manifest = ContextManifest.model_validate(raw_manifest)
        except ValidationError as error:
            raise TaskFactConflict(
                "review_recovery_manifest_invalid", "审查接手的材料清单无法核验"
            ) from error
        if manifest.investigation_run_id != run_id or manifest.role != "reviewer":
            raise TaskFactConflict("review_recovery_manifest_invalid", "材料清单与审查范围不一致")
        sources[call_id] = tuple(
            item
            for item in manifest.materials
            if item.kind in ("task_evidence", "task_working_summary")
        )
    original = sources.get(disconnected_id)
    recovered = sources.get(recovered_id)
    return original == recovered if original and recovered else None


async def _run_handoff(session: AsyncSession, run_id: UUID) -> RecoveryRunHandoff | None:
    handoff = await session.scalar(
        select(InvestigationTerminalHandoffRow).where(
            InvestigationTerminalHandoffRow.investigation_run_id == run_id
        )
    )
    if handoff is None:
        return None
    record = await validated_handoff(session, handoff)
    review_id = await session.scalar(
        select(InvestigationHypothesisReviewRouteRow.hypothesis_review_id).where(
            InvestigationHypothesisReviewRouteRow.id == record.source_review_route_id,
            InvestigationHypothesisReviewRouteRow.investigation_run_id == run_id,
        )
    )
    if review_id is None and record.insufficient_evidence is None:
        raise TaskFactConflict("handoff_integrity_violation", "交接缺少来源审查")
    return RecoveryRunHandoff(
        id=record.id,
        investigation_attempt_id=record.investigation_attempt_id,
        source_review_id=review_id,
        destination=record.destination,
        created_at=record.created_at,
    )


async def read_review_recovery_trace(
    factory: async_sessionmaker[AsyncSession], run_id: UUID
) -> ReviewRecoveryTrace | None:
    async with factory() as session:
        # Worker 仍可接手或结算，整条轨迹取自同一个已提交快照。
        await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        run = await session.get(InvestigationRunRow, run_id)
        if run is None:
            raise InvestigationRunNotFound(run_id)
        budget = await read_budget_snapshot(session, run)
        reviews = [
            call
            for call in budget.calls
            if call.operation is CallOperation.REVIEW and call.invocation_index == 0
        ]
        disconnected = next(
            (
                call
                for call in reviews
                if call.status == "unknown" and call.error_code == "model_response_disconnected"
            ),
            None,
        )
        if disconnected is None:
            return None

        original = await session.get(InvestigationAttemptRow, disconnected.investigation_attempt_id)
        if original is None or original.investigation_run_id != run_id:
            raise TaskFactConflict("review_recovery_attempt_missing", "断连调用缺少原调查尝试")
        attempts = await session.scalars(
            select(InvestigationAttemptRow)
            .where(
                InvestigationAttemptRow.investigation_run_id == run_id,
                InvestigationAttemptRow.work_item_id == original.work_item_id,
                InvestigationAttemptRow.attempt_number >= original.attempt_number,
            )
            .order_by(InvestigationAttemptRow.attempt_number)
        )
        calls = [call for call in reviews if call.sequence >= disconnected.sequence]
        review = await session.scalar(
            select(InvestigationHypothesisReviewRow).where(
                InvestigationHypothesisReviewRow.investigation_run_id == run_id,
                InvestigationHypothesisReviewRow.source_call_id.in_(
                    [call.id for call in calls if call.status == "succeeded"]
                ),
            )
        )
        receipts = None
        same_evidence = None
        if review is not None:
            receipts = await read_review_evidence(session, review)
            same_evidence = await _same_evidence_sources(
                session, run_id, disconnected.id, review.source_call_id
            )
        return ReviewRecoveryTrace(
            investigation_run_id=run_id,
            run_status=InvestigationRunStatus(run.status),
            deadline=budget.deadline,
            reserved_model_calls=budget.reserved_model_calls,
            reserved_tool_calls=budget.reserved_tool_calls,
            attempts=tuple(
                RecoveryAttempt.model_validate(row, from_attributes=True) for row in attempts
            ),
            review_calls=tuple(_review_call(call, disconnected) for call in calls),
            recovered_review_call_id=review.source_call_id if review else None,
            same_evidence_sources=same_evidence,
            evidence_reads=receipts,
            run_handoff=await _run_handoff(session, run_id),
        )
