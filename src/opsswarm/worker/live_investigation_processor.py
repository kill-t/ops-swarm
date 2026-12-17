"""从调查任务启动或恢复现场 v16，并返回终端交接引用。"""

from collections.abc import Callable

from opsswarm.agents.workflows.live_investigation_graph import LiveInvestigationGraph
from opsswarm.investigation.context.hashing import content_hash
from opsswarm.investigation.handoff.review_budget import synthesis_input_rejection
from opsswarm.investigation.models import (
    InvestigationMode,
    WorkItemKind,
)
from opsswarm.investigation.review.service import FollowUpReviewBudgetExhausted
from opsswarm.investigation.synthesis.abstention import SynthesisNeedsHuman
from opsswarm.investigation.synthesis.service import FollowUpSynthesisInputExceeded
from opsswarm.investigation.workflow_versions import (
    WorkflowVersion,
    is_live_dynamic_source,
)
from opsswarm.worker.runner import ProcessorContext, TerminalProcessorOutcome


class LiveInvestigationProcessor:
    """历史 v3 图不自动升级；返回后由业务事务验证并释放父租约。"""

    def __init__(
        self,
        *,
        factory: Callable[[ProcessorContext], LiveInvestigationGraph],
        model_name: str,
    ) -> None:
        self._factory = factory
        self._model_name = model_name

    async def process(self, context: ProcessorContext) -> TerminalProcessorOutcome:
        if (
            context.workflow_version is not WorkflowVersion.V3
            or context.mode is not InvestigationMode.MULTI_AGENT
            or not is_live_dynamic_source(
                context.graph_version,
                context.data_source_mode.value,
                context.evidence_policy_version,
            )
            or context.work_item_kind is not WorkItemKind.RUN_MULTI_AGENT_INVESTIGATION
            or context.graph_thread_id is None
        ):
            raise ValueError("动态处理器只接受来源匹配的当前图及v3多Agent调查")
        graph = self._factory(context)
        try:
            if await graph.has_checkpoint(thread_id=context.graph_thread_id):
                result = await graph.resume(thread_id=context.graph_thread_id)
            else:
                result = await graph.investigate(context.request, thread_id=context.graph_thread_id)
        except SynthesisNeedsHuman as error:
            return TerminalProcessorOutcome(
                source_review_route_id=None,
                source_sha256=content_hash(error.source),
                model_name=self._model_name,
                unreviewed_round_id=error.round_id,
                insufficient_evidence=error.source,
            )
        except FollowUpSynthesisInputExceeded as error:
            route = error.execution.review_route
            plan = error.execution.follow_up_plan
            assert plan is not None
            return TerminalProcessorOutcome(
                source_review_route_id=route.id,
                source_sha256=route.content_sha256,
                model_name=self._model_name,
                unreviewed_round_id=plan.round_id,
                synthesis_input_rejection=synthesis_input_rejection(error.diagnostics),
            )
        except FollowUpReviewBudgetExhausted as error:
            route = error.synthesis.review_route
            hypothesis = error.synthesis.follow_up_hypothesis
            assert hypothesis is not None
            return TerminalProcessorOutcome(
                source_review_route_id=route.id,
                source_sha256=route.content_sha256,
                model_name=self._model_name,
                unreviewed_round_id=hypothesis.round_id,
                unreviewed_hypothesis_id=hypothesis.id,
            )
        route = (
            result.third_round_review_route or result.follow_up_review_route or result.review_route
        )
        if route.decision.route == "follow_up":
            raise ValueError("动态图尚未到达终端，不能交接中间补查路由")
        return TerminalProcessorOutcome(
            source_review_route_id=route.id,
            source_sha256=route.content_sha256,
            model_name=self._model_name,
        )
