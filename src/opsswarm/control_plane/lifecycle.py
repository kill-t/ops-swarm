"""控制面服务注入、数据库装配及资源生命周期。"""

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, fields
from datetime import datetime

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from opsswarm.approval.candidate.store import CandidateApprovalStore
from opsswarm.approval.conditions.store import ConditionApprovalStore
from opsswarm.approval.decision.store import CandidateDecisionStore
from opsswarm.approval.persistence import ApprovalRequestStore
from opsswarm.approval.reinvestigation_candidate.queries import ReflowApprovalQueries
from opsswarm.approval.reinvestigation_decision.queries import ReflowApprovalDecisionQueries
from opsswarm.database import Database, DatabaseSettings
from opsswarm.evaluation.persistence import EvaluationStore
from opsswarm.execution.candidate.store import CandidatePreflightStore
from opsswarm.execution.conditions.store import CandidateConditionStore
from opsswarm.execution.persistence import OperationExecutionStore
from opsswarm.execution.release.store import CandidateReleaseRequestStore
from opsswarm.execution.release_jobs.operator_store import ReleaseExecutionOperatorStore
from opsswarm.experience.lifecycle_store import ExperienceLifecycleStore
from opsswarm.experience.replacement_store import ExperienceReplacementStore
from opsswarm.experience.review_store import ExperienceReviewStore
from opsswarm.experience.search_store import ExperienceSearchStore
from opsswarm.experience.store import ExperienceStore
from opsswarm.follow_up.persistence import ReportActionItemStore
from opsswarm.identity.settings import OperatorAuthSettings
from opsswarm.identity.store import OperatorAuthorizationStore
from opsswarm.incidents.convergence.store import CandidateIncidentConvergenceStore
from opsswarm.incidents.persistence import IncidentStore
from opsswarm.investigation.budget.queries import CallBudgetQueries
from opsswarm.investigation.candidate.store import CandidateStore
from opsswarm.investigation.human_prepare.store import HumanPreparationStore
from opsswarm.investigation.human_review.store import HumanReviewStore
from opsswarm.investigation.human_wait.store import HumanWaitStore
from opsswarm.investigation.persistence import InvestigationStore
from opsswarm.investigation.reinvestigation.store import CandidateReinvestigationStore
from opsswarm.investigation.reinvestigation_candidate.queries import ReflowCandidateQueries
from opsswarm.investigation.reinvestigation_coordination.queries import ReflowQueries
from opsswarm.investigation.reinvestigation_dispatch.queries import DispatchQueries
from opsswarm.investigation.reinvestigation_execution.queries import ExecutionQueries
from opsswarm.investigation.reinvestigation_review.queries import ReflowReviewQueries
from opsswarm.investigation.reinvestigation_routing.queries import ReflowRoutingQueries
from opsswarm.investigation.reinvestigation_synthesis.queries import SynthesisQueries
from opsswarm.investigation.settlement.store import CandidateSettlementStore
from opsswarm.investigation.tasks.queries import CollaborationQueries
from opsswarm.observability import TracingRuntime
from opsswarm.planning.candidate.store import CandidatePlanStore
from opsswarm.planning.persistence import ActionPlanStore
from opsswarm.planning.reinvestigation_candidate.queries import ReflowPlanQueries
from opsswarm.reports.persistence import IncidentReportStore
from opsswarm.verification.candidate.queries import CandidateRecoveryQueries
from opsswarm.verification.persistence import VerificationStore
from opsswarm.workroom import WorkroomStore


@dataclass(frozen=True, kw_only=True)
class ControlPlaneServices:
    """统一记录控制面可注入服务，显式装配默认数据库服务。"""

    incident_store: IncidentStore | None = None
    investigation_store: InvestigationStore | None = None
    action_plan_store: ActionPlanStore | None = None
    approval_request_store: ApprovalRequestStore | None = None
    operation_execution_store: OperationExecutionStore | None = None
    verification_store: VerificationStore | None = None
    workroom_store: WorkroomStore | None = None
    evaluation_store: EvaluationStore | None = None
    incident_report_store: IncidentReportStore | None = None
    report_action_item_store: ReportActionItemStore | None = None
    collaboration_queries: CollaborationQueries | None = None
    call_budget_queries: CallBudgetQueries | None = None
    operator_authorization_store: OperatorAuthorizationStore | None = None
    human_wait_store: HumanWaitStore | None = None
    human_preparation_store: HumanPreparationStore | None = None
    reflow_plan_queries: ReflowPlanQueries | None = None
    candidate_plan_store: CandidatePlanStore | None = None
    reflow_approval_queries: ReflowApprovalQueries | None = None
    reflow_approval_decision_queries: ReflowApprovalDecisionQueries | None = None
    candidate_approval_store: CandidateApprovalStore | None = None
    candidate_decision_store: CandidateDecisionStore | None = None
    candidate_preflight_store: CandidatePreflightStore | None = None
    candidate_condition_store: CandidateConditionStore | None = None
    candidate_release_request_store: CandidateReleaseRequestStore | None = None
    release_execution_store: ReleaseExecutionOperatorStore | None = None
    candidate_recovery_queries: CandidateRecoveryQueries | None = None
    candidate_settlement_store: CandidateSettlementStore | None = None
    candidate_incident_convergence_store: CandidateIncidentConvergenceStore | None = None
    candidate_reinvestigation_store: CandidateReinvestigationStore | None = None
    reflow_queries: ReflowQueries | None = None
    dispatch_queries: DispatchQueries | None = None
    execution_queries: ExecutionQueries | None = None
    reflow_synthesis_queries: SynthesisQueries | None = None
    reflow_candidate_queries: ReflowCandidateQueries | None = None
    reflow_review_queries: ReflowReviewQueries | None = None
    reflow_routing_queries: ReflowRoutingQueries | None = None
    condition_approval_store: ConditionApprovalStore | None = None
    candidate_store: CandidateStore | None = None
    human_review_store: HumanReviewStore | None = None
    experience_store: ExperienceStore | None = None
    experience_review_store: ExperienceReviewStore | None = None
    experience_lifecycle_store: ExperienceLifecycleStore | None = None
    experience_search_store: ExperienceSearchStore | None = None
    experience_replacement_store: ExperienceReplacementStore | None = None

    def uses_injected_core(self) -> bool:
        stores = (
            self.incident_store,
            self.investigation_store,
            self.action_plan_store,
            self.approval_request_store,
            self.operation_execution_store,
            self.verification_store,
            self.workroom_store,
            self.evaluation_store,
        )
        if any(store is not None for store in stores):
            if any(store is None for store in stores):
                raise RuntimeError("注入控制面仓储时必须同时提供八个仓储")
            return True
        return False

    def bind(self, application: FastAPI) -> None:
        for service_field in fields(self):
            setattr(application.state, service_field.name, getattr(self, service_field.name))

    def with_database(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        auth_settings: OperatorAuthSettings,
        clock: Callable[[], datetime],
    ) -> "ControlPlaneServices":
        return ControlPlaneServices(
            human_wait_store=self.human_wait_store or HumanWaitStore(factory, clock=clock),
            human_preparation_store=self.human_preparation_store
            or HumanPreparationStore(factory, clock=clock),
            condition_approval_store=self.condition_approval_store
            or ConditionApprovalStore(factory, clock=clock),
            candidate_release_request_store=self.candidate_release_request_store
            or CandidateReleaseRequestStore(factory, clock=clock),
            reflow_routing_queries=self.reflow_routing_queries
            or ReflowRoutingQueries(factory, clock=clock),
            reflow_candidate_queries=self.reflow_candidate_queries
            or ReflowCandidateQueries(factory, clock=clock),
            reflow_review_queries=self.reflow_review_queries
            or ReflowReviewQueries(factory, clock=clock),
            reflow_synthesis_queries=self.reflow_synthesis_queries
            or SynthesisQueries(factory, clock=clock),
            execution_queries=self.execution_queries or ExecutionQueries(factory, clock=clock),
            dispatch_queries=self.dispatch_queries or DispatchQueries(factory, clock=clock),
            reflow_queries=self.reflow_queries or ReflowQueries(factory, clock=clock),
            candidate_reinvestigation_store=self.candidate_reinvestigation_store
            or CandidateReinvestigationStore(factory, clock=clock),
            candidate_incident_convergence_store=self.candidate_incident_convergence_store
            or CandidateIncidentConvergenceStore(factory, clock=clock),
            candidate_settlement_store=self.candidate_settlement_store
            or CandidateSettlementStore(factory, clock=clock),
            candidate_recovery_queries=self.candidate_recovery_queries
            or CandidateRecoveryQueries(factory),
            release_execution_store=self.release_execution_store
            or ReleaseExecutionOperatorStore(
                factory, auth_provider=lambda: auth_settings, clock=clock
            ),
            candidate_condition_store=self.candidate_condition_store
            or CandidateConditionStore(factory, clock=clock),
            candidate_preflight_store=self.candidate_preflight_store
            or CandidatePreflightStore(factory, clock=clock),
            candidate_decision_store=self.candidate_decision_store
            or CandidateDecisionStore(factory, clock=clock),
            reflow_approval_decision_queries=self.reflow_approval_decision_queries
            or ReflowApprovalDecisionQueries(factory, clock=clock),
            reflow_approval_queries=self.reflow_approval_queries
            or ReflowApprovalQueries(factory, clock=clock),
            candidate_approval_store=self.candidate_approval_store
            or CandidateApprovalStore(factory, clock=clock),
            reflow_plan_queries=self.reflow_plan_queries or ReflowPlanQueries(factory, clock=clock),
            candidate_plan_store=self.candidate_plan_store
            or CandidatePlanStore(factory, clock=clock),
            candidate_store=self.candidate_store or CandidateStore(factory, clock=clock),
            human_review_store=self.human_review_store or HumanReviewStore(factory, clock=clock),
            experience_store=self.experience_store or ExperienceStore(factory, clock=clock),
            experience_review_store=self.experience_review_store
            or ExperienceReviewStore(factory, clock=clock),
            experience_lifecycle_store=self.experience_lifecycle_store
            or ExperienceLifecycleStore(factory, clock=clock),
            experience_search_store=self.experience_search_store
            or ExperienceSearchStore(factory, clock=clock),
            experience_replacement_store=self.experience_replacement_store
            or ExperienceReplacementStore(factory, clock=clock),
            operator_authorization_store=OperatorAuthorizationStore(factory),
            incident_store=IncidentStore(factory),
            investigation_store=InvestigationStore(factory),
            action_plan_store=ActionPlanStore(factory),
            approval_request_store=ApprovalRequestStore(factory),
            operation_execution_store=OperationExecutionStore(factory),
            verification_store=VerificationStore(factory),
            workroom_store=WorkroomStore(factory),
            evaluation_store=EvaluationStore(factory),
            incident_report_store=IncidentReportStore(factory),
            report_action_item_store=ReportActionItemStore(factory),
            collaboration_queries=CollaborationQueries(factory),
            call_budget_queries=CallBudgetQueries(factory),
        )


def create_lifespan(
    services: ControlPlaneServices,
    *,
    database_settings: DatabaseSettings | None,
    auth_settings: OperatorAuthSettings,
    tracing_runtime: TracingRuntime,
    clock: Callable[[], datetime],
) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    """按资源取得顺序登记清理，启动失败与正常退出共用释放路径。"""

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        async with AsyncExitStack() as resources:
            resources.callback(tracing_runtime.shutdown)
            if services.uses_injected_core():
                services.bind(application)
            else:
                settings = (
                    database_settings if database_settings is not None else DatabaseSettings()
                )
                database = Database(settings.database_url)
                resources.push_async_callback(database.dispose)
                application.state.database = database
                services.with_database(
                    database.session_factory, auth_settings=auth_settings, clock=clock
                ).bind(application)
            yield

    return lifespan
