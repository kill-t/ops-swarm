"""从完成的补查事实和共享账本复核预算交接。"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from opsswarm.investigation.budget.contracts import CallBudgetPolicy, CallOperation
from opsswarm.investigation.budget.input_diagnostics import (
    InputDiagnostics,
    ModelInputBudgetExceeded,
)
from opsswarm.investigation.budget.model_contracts import ModelBudgetPolicy
from opsswarm.investigation.budget.tables import CallReservationRow
from opsswarm.investigation.context.dispatch import build_context
from opsswarm.investigation.context.loading import load_sources
from opsswarm.investigation.coordination.tables import InvestigationCoordinationPlanRow
from opsswarm.investigation.handoff.contracts import SynthesisInputRejection
from opsswarm.investigation.persistence.tables import InvestigationRunRow
from opsswarm.investigation.review_routing.contracts import ReviewRoutingRecord
from opsswarm.investigation.synthesis.input import build_synthesis_input
from opsswarm.investigation.synthesis.persistence import validated_open_hypothesis
from opsswarm.investigation.synthesis.tables import InvestigationOpenHypothesisRow
from opsswarm.investigation.tasks.errors import TaskFactConflict
from opsswarm.investigation.tasks.tables import InvestigationRoundRow
from opsswarm.investigation.workflow_versions import is_live_dynamic_source


def synthesis_input_rejection(diagnostics: InputDiagnostics) -> SynthesisInputRejection:
    return SynthesisInputRejection(
        input_bytes=diagnostics.input_bytes,
        estimated_input_tokens=diagnostics.estimated_input_tokens,
        input_token_capacity=diagnostics.input_token_capacity,
        largest_layer=diagnostics.largest_layer,
        largest_layer_bytes=max(layer.input_bytes for layer in diagnostics.layers),
    )


async def validate_synthesis_input_source(
    session: AsyncSession,
    run: InvestigationRunRow,
    route: ReviewRoutingRecord,
    latest_round: InvestigationRoundRow,
    rejection: SynthesisInputRejection,
    handoff_at: datetime,
) -> None:
    """从已提交的二轮结果复算同一拒绝，锁内排除已发出的根调用。"""

    plan = await session.get(InvestigationCoordinationPlanRow, latest_round.id)
    if (
        not is_live_dynamic_source(
            run.graph_version, run.data_source_mode, run.evidence_policy_version
        )
        or route.decision.route != "follow_up"
        or route.decision.round_number != 1
        or latest_round.round_number != 2
        or latest_round.completed_at is None
        or latest_round.completed_at > handoff_at
        or plan is None
        or plan.investigation_run_id != run.id
        or plan.source_review_route_id != route.id
        or run.model_budget is None
    ):
        raise TaskFactConflict("handoff_synthesis_input_scope", "综合超限交接须来自原第二轮补查")
    existing = await session.scalar(
        select(CallReservationRow.id)
        .where(
            CallReservationRow.investigation_run_id == run.id,
            CallReservationRow.invocation_index == 1,
            CallReservationRow.operation.in_((CallOperation.SYNTHESIZE, CallOperation.REVIEW)),
        )
        .limit(1)
    )
    hypothesis = await session.scalar(
        select(InvestigationOpenHypothesisRow.id)
        .where(
            InvestigationOpenHypothesisRow.round_id == latest_round.id,
        )
        .limit(1)
    )
    if existing is not None or hypothesis is not None:
        raise TaskFactConflict("handoff_synthesis_input_started", "第二轮根阶段已有调用或综合事实")
    sources = await load_sources(session, run, CallOperation.SYNTHESIZE, None, invocation_index=1)
    supplied = build_synthesis_input(
        sources.request,
        [task.result.result for task in sources.tasks if task.result is not None],
        round_number=2,
    )
    try:
        build_context(
            supplied,
            sources,
            CallOperation.SYNTHESIZE,
            ModelBudgetPolicy.model_validate(run.model_budget),
        )
    except ModelInputBudgetExceeded as error:
        if (
            error.diagnostics.violations == ("model_input_budget_exceeded",)
            and synthesis_input_rejection(error.diagnostics) == rejection
        ):
            return
    raise TaskFactConflict("handoff_synthesis_input_invalid", "无法复核第二轮综合的原输入超限")


async def validate_review_budget_source(
    session: AsyncSession,
    run: InvestigationRunRow,
    route: ReviewRoutingRecord,
    latest_round: InvestigationRoundRow,
    hypothesis_id: UUID,
    handoff_at: datetime,
) -> None:
    if (
        not is_live_dynamic_source(
            run.graph_version, run.data_source_mode, run.evidence_policy_version
        )
        or run.call_budget is None
        or route.decision.route != "follow_up"
        or route.decision.round_number != 1
        or latest_round.round_number != 2
        or latest_round.completed_at is None
    ):
        raise TaskFactConflict(
            "handoff_review_budget_scope", "预算交接须来自当前已完成的第二轮补查"
        )
    plan = await session.get(InvestigationCoordinationPlanRow, latest_round.id)
    hypothesis = await session.get(InvestigationOpenHypothesisRow, hypothesis_id)
    if (
        plan is None
        or plan.investigation_run_id != run.id
        or plan.source_review_route_id != route.id
        or hypothesis is None
        or hypothesis.investigation_run_id != run.id
        or hypothesis.round_id != latest_round.id
        or not latest_round.completed_at <= hypothesis.created_at <= handoff_at
    ):
        raise TaskFactConflict("handoff_review_budget_source", "预算交接缺少同轮可信综合来源")
    model_count, review_count = (
        await session.execute(
            select(
                func.count().filter(CallReservationRow.kind == "model"),
                func.count().filter(
                    CallReservationRow.operation == CallOperation.REVIEW.value,
                    CallReservationRow.invocation_index == 1,
                ),
            ).where(CallReservationRow.investigation_run_id == run.id)
        )
    ).one()
    if (
        review_count
        or model_count < CallBudgetPolicy.model_validate(run.call_budget).max_model_calls
    ):
        raise TaskFactConflict("handoff_review_budget_invalid", "模型次数未耗尽或二审已有调用")
    await validated_open_hypothesis(session, hypothesis)
