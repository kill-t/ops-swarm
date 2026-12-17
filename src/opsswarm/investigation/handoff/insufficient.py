"""从最高完成轮次及原综合账本核对证据不足交接。"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from opsswarm.investigation.budget.contracts import CallOperation
from opsswarm.investigation.budget.tables import CallReservationRow
from opsswarm.investigation.context.hashing import content_hash
from opsswarm.investigation.context.loading import load_sources
from opsswarm.investigation.persistence.tables import InvestigationRunRow
from opsswarm.investigation.synthesis.abstention import (
    SYNTHESIS_OUTCOME_POLICY,
    InsufficientEvidence,
    SynthesisAbstentionResult,
)
from opsswarm.investigation.synthesis.persistence import validated_synthesis_call
from opsswarm.investigation.synthesis.policy import validate_abstention_evidence
from opsswarm.investigation.synthesis.tables import InvestigationOpenHypothesisRow
from opsswarm.investigation.tasks.errors import TaskFactConflict
from opsswarm.investigation.tasks.tables import InvestigationRoundRow
from opsswarm.investigation.workflow_versions import LIVE_DYNAMIC_INVESTIGATION_GRAPH_VERSION


def _invalid() -> TaskFactConflict:
    return TaskFactConflict("handoff_insufficient_source_invalid", "证据不足交接与原轮次不符")


async def validate_insufficient_source(
    session: AsyncSession,
    run: InvestigationRunRow,
    round_id: UUID,
    source_hash: str,
    decision: InsufficientEvidence,
    handoff_at: datetime,
) -> None:
    if (
        run.graph_version != LIVE_DYNAMIC_INVESTIGATION_GRAPH_VERSION
        or run.synthesis_outcome_policy != SYNTHESIS_OUTCOME_POLICY
        or content_hash(decision) != source_hash
    ):
        raise _invalid()
    rounds = (
        await session.scalars(
            select(InvestigationRoundRow)
            .where(InvestigationRoundRow.investigation_run_id == run.id)
            .order_by(InvestigationRoundRow.round_number)
        )
    ).all()
    if (
        not rounds
        or rounds[-1].id != round_id
        or any(item.status != "completed" for item in rounds)
        or rounds[-1].completed_at is None
        or rounds[-1].completed_at > handoff_at
    ):
        raise _invalid()
    index = rounds[-1].round_number - 1
    sources = await load_sources(
        session, run, CallOperation.SYNTHESIZE, None, invocation_index=index
    )
    evidence_ids = {
        evidence.evidence_id
        for task in sources.tasks
        for evidence in task.evidence.snapshot.evidence
    }
    calls = (
        await session.scalars(
            select(CallReservationRow).where(
                CallReservationRow.investigation_run_id == run.id,
                CallReservationRow.invocation_index == index,
                CallReservationRow.operation.in_(("synthesize", "review")),
            )
        )
    ).all()
    if (
        any(call.operation != "synthesize" for call in calls)
        or await session.scalar(
            select(InvestigationOpenHypothesisRow.id)
            .where(InvestigationOpenHypothesisRow.round_id == round_id)
            .limit(1)
        )
        is not None
        or await session.scalar(
            select(CallReservationRow.id)
            .where(
                CallReservationRow.investigation_run_id == run.id,
                CallReservationRow.status == "reserved",
            )
            .limit(1)
        )
        is not None
    ):
        raise _invalid()
    if decision.reason == "empty_snapshot":
        if evidence_ids or calls:
            raise _invalid()
        return
    matched = [call for call in calls if call.status == "succeeded"]
    if (
        not evidence_ids
        or len(matched) != 1
        or matched[0].id != decision.source_call_id
        or matched[0].finished_at is None
        or not rounds[-1].completed_at <= matched[0].finished_at <= handoff_at
    ):
        raise _invalid()
    _, result, _ = await validated_synthesis_call(
        session, run, matched[0].id, expected_round_number=index + 1
    )
    if (
        not isinstance(result, SynthesisAbstentionResult)
        or result.abstention != decision.abstention
    ):
        raise _invalid()
    validate_abstention_evidence(result.abstention, evidence_ids)
