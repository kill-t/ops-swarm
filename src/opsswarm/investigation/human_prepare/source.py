"""从原交接的真实成功审查与人工事件前缀重建准备来源。"""

from sqlalchemy.ext.asyncio import AsyncSession

from opsswarm.investigation.budget.contracts import CallBudgetPolicy
from opsswarm.investigation.budget.model_contracts import ModelBudgetPolicy
from opsswarm.investigation.context.review_evidence import resolve_review_evidence
from opsswarm.investigation.context.review_facts_source import load_review_facts_summaries
from opsswarm.investigation.handoff.contracts import BUDGET_HANDOFF_VERSION
from opsswarm.investigation.human_prepare.contracts import PreparationError, PreparationSource
from opsswarm.investigation.human_wait.state import load_wait_state
from opsswarm.investigation.human_wait.validation import project_wait_state
from opsswarm.investigation.persistence.tables import InvestigationRunRow
from opsswarm.investigation.review.contracts import HypothesisReviewRecord
from opsswarm.investigation.review.persistence import validated_review_call
from opsswarm.investigation.review.tables import InvestigationHypothesisReviewRow
from opsswarm.investigation.review_routing.contracts import ReviewRoutingRecord
from opsswarm.investigation.review_routing.tables import InvestigationHypothesisReviewRouteRow
from opsswarm.investigation.tasks.errors import TaskFactConflict
from opsswarm.investigation.workflow_versions import LIVE_DYNAMIC_INVESTIGATION_GRAPH_VERSION


async def load_preparation_source(
    session: AsyncSession, run: InvestigationRunRow, *, wait_version: int
) -> PreparationSource:
    handoff, current = await load_wait_state(session, run.id)
    if handoff.insufficient_evidence is not None:
        raise PreparationError(
            "human_preparation_insufficient_evidence", "本轮证据不足交接尚无独立审查，不能准备重评"
        )
    if handoff.synthesis_input_rejection is not None:
        raise PreparationError(
            "human_preparation_synthesis_input_exceeded", "第二轮补查尚未综合及审查，不能准备重评"
        )
    if handoff.version == BUDGET_HANDOFF_VERSION:
        raise PreparationError(
            "human_preparation_review_budget_exhausted", "补查材料尚未审查，原模型调用额度已耗尽"
        )
    if not 2 <= wait_version <= 16 or len(current.events) < wait_version - 1:
        raise PreparationError("human_preparation_source_conflict", "准备缺少完整人工补充前缀")
    prefix = current.events[: wait_version - 1]
    if any(event.action != "supplement" for event in prefix):
        raise PreparationError("human_preparation_source_conflict", "取消不能成为准备输入")
    route_row = await session.get(
        InvestigationHypothesisReviewRouteRow, handoff.source_review_route_id
    )
    assert route_row is not None  # 上面的完整交接核验已经验证该来源链。
    route = ReviewRoutingRecord.model_validate(route_row, from_attributes=True)
    if route.decision.follow_up_scope and route.decision.follow_up_scope.has_uncovered_targets:
        raise PreparationError(
            "human_preparation_follow_up_scope_uncovered", "关键补查目标缺少授权来源，不能准备重评"
        )
    review_row = await session.get(InvestigationHypothesisReviewRow, route.hypothesis_review_id)
    assert review_row is not None
    review = HypothesisReviewRecord.model_validate(review_row, from_attributes=True)
    prior_input, _, prior_manifest = await validated_review_call(
        session, run, review.source_call_id, expected_round_number=route.decision.round_number
    )
    if run.started_at is None or run.call_budget is None or run.model_budget is None:
        raise PreparationError("human_preparation_source_conflict", "原运行缺少固定预算来源")
    source = PreparationSource(
        handoff=handoff,
        wait=project_wait_state(handoff, prefix),
        route=route,
        review=review,
        prior_input=prior_input,
        prior_manifest=prior_manifest,
        call_budget=CallBudgetPolicy.model_validate(run.call_budget),
        model_budget=ModelBudgetPolicy.model_validate(run.model_budget),
        started_at=run.started_at,
    )
    if run.graph_version != LIVE_DYNAMIC_INVESTIGATION_GRAPH_VERSION:
        return source
    try:
        evidence = await resolve_review_evidence(session, run, route.round_id, prior_manifest)
        summaries = await load_review_facts_summaries(
            session, route.round_id, prior_input, prior_manifest
        )
    except TaskFactConflict as error:
        raise PreparationError(
            "human_preparation_integrity_violation", "现场重评无法按清单读回原审查证据"
        ) from error
    return source.with_review_evidence(evidence, summaries)
