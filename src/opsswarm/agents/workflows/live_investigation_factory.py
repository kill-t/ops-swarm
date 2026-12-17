"""为现场调查按持久来源装配多轮图。"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING

from langchain_openai import ChatOpenAI
from langgraph.checkpoint.base import BaseCheckpointSaver
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from opsswarm.agents.harness.specialist import EvidenceLoopAnalyst
from opsswarm.agents.workflows.live_investigation_graph import LiveInvestigationGraph
from opsswarm.investigation.budget.policy import CallBudgetExceeded
from opsswarm.investigation.budget.runtime import BudgetedCallRunner
from opsswarm.investigation.budget.store import CallBudgetStore
from opsswarm.investigation.coordination.planner import CoordinationPlanner
from opsswarm.investigation.follow_up_planning.service import (
    FollowUpPlanService,
    ThirdRoundPlanService,
)
from opsswarm.investigation.graph_thread import build_graph_thread_id
from opsswarm.investigation.live import LiveInvestigationDataSource
from opsswarm.investigation.loop.service import EvidenceLoopService
from opsswarm.investigation.models import InvestigationMode
from opsswarm.investigation.query_execution import ReadOnlyQueryExecutor
from opsswarm.investigation.review.service import (
    IndependentHypothesisReviewer,
    SecondRoundHypothesisReviewer,
    ThirdRoundHypothesisReviewer,
)
from opsswarm.investigation.review_routing.service import (
    ReviewRoutingService,
    SecondRoundReviewRoutingService,
    ThirdRoundReviewRoutingService,
)
from opsswarm.investigation.synthesis.service import (
    FirstRoundSynthesizer,
    SecondRoundSynthesizer,
    ThirdRoundSynthesizer,
)
from opsswarm.investigation.tasks.evidence_store import TaskEvidenceStore
from opsswarm.investigation.tasks.queries import CollaborationQueries
from opsswarm.investigation.tasks.runtime import DynamicTaskRuntime
from opsswarm.investigation.tasks.store import InvestigationTaskStore, utc_now
from opsswarm.investigation.workflow_versions import (
    LIVE_DYNAMIC_INVESTIGATION_GRAPH_VERSION,
    WorkflowVersion,
    is_live_dynamic_source,
)

if TYPE_CHECKING:
    from opsswarm.worker.runner import ProcessorContext


class LiveInvestigationGraphFactory:
    """以持久观测截止装配现场 graph-v16。"""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        data_source: LiveInvestigationDataSource,
        model: ChatOpenAI,
        checkpointer: BaseCheckpointSaver[str],
        query_executor: ReadOnlyQueryExecutor,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._session_factory = session_factory
        self._source = data_source
        self._model = model
        self._checkpointer = checkpointer
        self._clock = clock
        self._query_executor = query_executor

    def __call__(self, context: ProcessorContext) -> LiveInvestigationGraph:
        if (
            context.workflow_version is not WorkflowVersion.V3
            or context.graph_version != LIVE_DYNAMIC_INVESTIGATION_GRAPH_VERSION
        ):
            raise ValueError("第三轮停止路由图只接受当前图版本的 v3 调查")
        if (
            context.mode is not InvestigationMode.MULTI_AGENT
            or not is_live_dynamic_source(
                context.graph_version,
                context.data_source_mode.value,
                context.evidence_policy_version,
            )
            or context.observation_cutoff_at is None
            or context.investigation_run_id is None
            or context.lease_token is None
            or context.graph_thread_id is None
            or context.graph_thread_id != build_graph_thread_id(context.investigation_run_id)
            or context.coordination_policy is None
            or context.call_budget is None
            or context.model_budget is None
            or context.context_policy_version != "summary-context-v1"
        ):
            raise ValueError("v3 第三轮停止路由图缺少完整的来源运行契约")
        source = self._source.bind_dynamic_window(
            run_id=context.investigation_run_id,
            service_name=context.request.service_name,
            cutoff=context.observation_cutoff_at,
            executor=self._query_executor,
        )
        profile = context.model_budget.profile
        if (
            profile.structured_output_method != "function_calling"
            or self._model.model_name != profile.model_name
            or self._model.max_retries != 0
            or self._model.n != 1
        ):
            raise CallBudgetExceeded("model_budget_profile_mismatch")
        runner = BudgetedCallRunner(
            run_id=context.investigation_run_id,
            lease_token=context.lease_token,
            store=CallBudgetStore(self._session_factory, clock=self._clock),
        )
        runtime = DynamicTaskRuntime(
            run_id=context.investigation_run_id,
            lease_token=context.lease_token,
            store=InvestigationTaskStore(self._session_factory, clock=self._clock),
            queries=CollaborationQueries(self._session_factory),
            snapshot_id=source.snapshot_id,
            snapshot_time=source.snapshot_time,
            data_source_mode="live",
            call_runner=runner,
            model_input_budget=True,
            evidence_store=TaskEvidenceStore(self._session_factory, clock=self._clock),
        )
        synthesizer = FirstRoundSynthesizer(
            self._session_factory,
            run_id=context.investigation_run_id,
            lease_token=context.lease_token,
            model=self._model,
            policy=context.model_budget,
            runner=runner,
            clock=self._clock,
        )
        reviewer = IndependentHypothesisReviewer(
            self._session_factory,
            run_id=context.investigation_run_id,
            lease_token=context.lease_token,
            model=self._model,
            policy=context.model_budget,
            runner=runner,
            clock=self._clock,
        )
        router = ReviewRoutingService(
            self._session_factory,
            run_id=context.investigation_run_id,
            lease_token=context.lease_token,
            clock=self._clock,
        )
        return LiveInvestigationGraph(
            run_id=context.investigation_run_id,
            planner=CoordinationPlanner(
                self._session_factory,
                run_id=context.investigation_run_id,
                lease_token=context.lease_token,
                model=self._model,
                clock=self._clock,
            ),
            policy=context.coordination_policy,
            observation_cutoff_at=source.snapshot_time,
            evidence_snapshot_id=source.snapshot_id,
            data_source=source,
            analyst=EvidenceLoopAnalyst(
                self._model,
                policy=context.model_budget,
                runner=runner,
                service=EvidenceLoopService(self._session_factory, context.investigation_run_id),
            ),
            task_runtime=runtime,
            synthesizer=synthesizer,
            reviewer=reviewer,
            router=router,
            follow_up_planner=FollowUpPlanService(
                self._session_factory,
                run_id=context.investigation_run_id,
                lease_token=context.lease_token,
                clock=self._clock,
            ),
            follow_up_synthesizer=SecondRoundSynthesizer(
                self._session_factory,
                run_id=context.investigation_run_id,
                lease_token=context.lease_token,
                model=self._model,
                policy=context.model_budget,
                runner=runner,
                clock=self._clock,
            ),
            follow_up_reviewer=SecondRoundHypothesisReviewer(
                self._session_factory,
                run_id=context.investigation_run_id,
                lease_token=context.lease_token,
                model=self._model,
                policy=context.model_budget,
                runner=runner,
                clock=self._clock,
            ),
            follow_up_router=SecondRoundReviewRoutingService(
                self._session_factory,
                run_id=context.investigation_run_id,
                lease_token=context.lease_token,
                clock=self._clock,
            ),
            third_round_planner=ThirdRoundPlanService(
                self._session_factory,
                run_id=context.investigation_run_id,
                lease_token=context.lease_token,
                clock=self._clock,
            ),
            third_round_synthesizer=ThirdRoundSynthesizer(
                self._session_factory,
                run_id=context.investigation_run_id,
                lease_token=context.lease_token,
                model=self._model,
                policy=context.model_budget,
                runner=runner,
                clock=self._clock,
            ),
            third_round_reviewer=ThirdRoundHypothesisReviewer(
                self._session_factory,
                run_id=context.investigation_run_id,
                lease_token=context.lease_token,
                model=self._model,
                policy=context.model_budget,
                runner=runner,
                clock=self._clock,
            ),
            third_round_router=ThirdRoundReviewRoutingService(
                self._session_factory,
                run_id=context.investigation_run_id,
                lease_token=context.lease_token,
                clock=self._clock,
            ),
            checkpointer=self._checkpointer,
        )
