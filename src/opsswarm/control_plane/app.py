"""OpsSwarm 控制面 FastAPI 应用工厂。"""

from datetime import UTC, datetime

from fastapi import Depends, FastAPI, Request, Response
from starlette.middleware.base import RequestResponseEndpoint

from opsswarm import __version__
from opsswarm.approval.candidate.store import CandidateApprovalStore
from opsswarm.approval.conditions.store import ConditionApprovalStore
from opsswarm.approval.decision.store import CandidateDecisionStore
from opsswarm.approval.persistence import ApprovalRequestStore
from opsswarm.approval.reinvestigation_candidate.queries import ReflowApprovalQueries
from opsswarm.approval.reinvestigation_decision.queries import ReflowApprovalDecisionQueries
from opsswarm.control_plane.error_handlers import register_exception_handlers
from opsswarm.control_plane.lifecycle import ControlPlaneServices, create_lifespan
from opsswarm.control_plane.routes import Clock, register_routes
from opsswarm.control_plane.schemas import ApiErrorResponse
from opsswarm.database import DatabaseSettings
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
from opsswarm.identity.api import authorize_control_request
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
from opsswarm.observability import (
    TracingRuntime,
    create_tracing_runtime,
    current_trace_id_hex,
)
from opsswarm.planning.candidate.store import CandidatePlanStore
from opsswarm.planning.persistence import ActionPlanStore
from opsswarm.planning.reinvestigation_candidate.queries import ReflowPlanQueries
from opsswarm.reports.persistence import IncidentReportStore
from opsswarm.verification.candidate.queries import CandidateRecoveryQueries
from opsswarm.verification.persistence import VerificationStore
from opsswarm.workroom import WorkroomStore


def utc_now() -> datetime:
    """返回带时区的当前 UTC 时间。"""

    return datetime.now(UTC)


def create_app(
    *,
    incident_store: IncidentStore | None = None,
    investigation_store: InvestigationStore | None = None,
    action_plan_store: ActionPlanStore | None = None,
    approval_request_store: ApprovalRequestStore | None = None,
    operation_execution_store: OperationExecutionStore | None = None,
    verification_store: VerificationStore | None = None,
    workroom_store: WorkroomStore | None = None,
    evaluation_store: EvaluationStore | None = None,
    incident_report_store: IncidentReportStore | None = None,
    report_action_item_store: ReportActionItemStore | None = None,
    collaboration_queries: CollaborationQueries | None = None,
    call_budget_queries: CallBudgetQueries | None = None,
    database_settings: DatabaseSettings | None = None,
    operator_auth_settings: OperatorAuthSettings | None = None,
    operator_authorization_store: OperatorAuthorizationStore | None = None,
    human_wait_store: HumanWaitStore | None = None,
    human_preparation_store: HumanPreparationStore | None = None,
    reflow_plan_queries: ReflowPlanQueries | None = None,
    candidate_plan_store: CandidatePlanStore | None = None,
    reflow_approval_queries: ReflowApprovalQueries | None = None,
    reflow_approval_decision_queries: ReflowApprovalDecisionQueries | None = None,
    candidate_approval_store: CandidateApprovalStore | None = None,
    candidate_decision_store: CandidateDecisionStore | None = None,
    candidate_preflight_store: CandidatePreflightStore | None = None,
    candidate_condition_store: CandidateConditionStore | None = None,
    candidate_release_request_store: CandidateReleaseRequestStore | None = None,
    release_execution_store: ReleaseExecutionOperatorStore | None = None,
    candidate_recovery_queries: CandidateRecoveryQueries | None = None,
    candidate_settlement_store: CandidateSettlementStore | None = None,
    candidate_incident_convergence_store: CandidateIncidentConvergenceStore | None = None,
    candidate_reinvestigation_store: CandidateReinvestigationStore | None = None,
    reflow_queries: ReflowQueries | None = None,
    dispatch_queries: DispatchQueries | None = None,
    execution_queries: ExecutionQueries | None = None,
    reflow_synthesis_queries: SynthesisQueries | None = None,
    reflow_candidate_queries: ReflowCandidateQueries | None = None,
    reflow_review_queries: ReflowReviewQueries | None = None,
    reflow_routing_queries: ReflowRoutingQueries | None = None,
    condition_approval_store: ConditionApprovalStore | None = None,
    candidate_store: CandidateStore | None = None,
    human_review_store: HumanReviewStore | None = None,
    experience_store: ExperienceStore | None = None,
    experience_review_store: ExperienceReviewStore | None = None,
    experience_lifecycle_store: ExperienceLifecycleStore | None = None,
    experience_search_store: ExperienceSearchStore | None = None,
    experience_replacement_store: ExperienceReplacementStore | None = None,
    tracing_runtime: TracingRuntime | None = None,
    clock: Clock = utc_now,
) -> FastAPI:
    """创建生产可管理数据库资源、测试可注入仓储的控制面应用。"""

    selected_tracing_runtime = tracing_runtime or create_tracing_runtime("opsswarm-control-plane")
    selected_auth_settings = (
        operator_auth_settings if operator_auth_settings is not None else OperatorAuthSettings()
    )

    services = ControlPlaneServices(
        incident_store=incident_store,
        investigation_store=investigation_store,
        action_plan_store=action_plan_store,
        approval_request_store=approval_request_store,
        operation_execution_store=operation_execution_store,
        verification_store=verification_store,
        workroom_store=workroom_store,
        evaluation_store=evaluation_store,
        incident_report_store=incident_report_store,
        report_action_item_store=report_action_item_store,
        collaboration_queries=collaboration_queries,
        call_budget_queries=call_budget_queries,
        operator_authorization_store=operator_authorization_store,
        human_wait_store=human_wait_store,
        human_preparation_store=human_preparation_store,
        reflow_plan_queries=reflow_plan_queries,
        candidate_plan_store=candidate_plan_store,
        reflow_approval_queries=reflow_approval_queries,
        reflow_approval_decision_queries=reflow_approval_decision_queries,
        candidate_approval_store=candidate_approval_store,
        candidate_decision_store=candidate_decision_store,
        candidate_preflight_store=candidate_preflight_store,
        candidate_condition_store=candidate_condition_store,
        candidate_release_request_store=candidate_release_request_store,
        release_execution_store=release_execution_store,
        candidate_recovery_queries=candidate_recovery_queries,
        candidate_settlement_store=candidate_settlement_store,
        candidate_incident_convergence_store=candidate_incident_convergence_store,
        candidate_reinvestigation_store=candidate_reinvestigation_store,
        reflow_queries=reflow_queries,
        dispatch_queries=dispatch_queries,
        execution_queries=execution_queries,
        reflow_synthesis_queries=reflow_synthesis_queries,
        reflow_candidate_queries=reflow_candidate_queries,
        reflow_review_queries=reflow_review_queries,
        reflow_routing_queries=reflow_routing_queries,
        condition_approval_store=condition_approval_store,
        candidate_store=candidate_store,
        human_review_store=human_review_store,
        experience_store=experience_store,
        experience_review_store=experience_review_store,
        experience_lifecycle_store=experience_lifecycle_store,
        experience_search_store=experience_search_store,
        experience_replacement_store=experience_replacement_store,
    )
    lifespan = create_lifespan(
        services,
        database_settings=database_settings,
        auth_settings=selected_auth_settings,
        tracing_runtime=selected_tracing_runtime,
        clock=clock,
    )

    app = FastAPI(
        title="OpsSwarm Control Plane",
        version=__version__,
        description="事故接收、调查状态与不可变时间线控制面。仅限本地 MVP 演练环境。",
        lifespan=lifespan,
        dependencies=[Depends(authorize_control_request)],
        responses={
            401: {"model": ApiErrorResponse, "description": "需要有效操作者认证"},
            403: {"model": ApiErrorResponse, "description": "操作者越权或身份声明不符"},
            503: {"model": ApiErrorResponse, "description": "授权审计不可用，命令未执行"},
        },
    )
    services.bind(app)
    app.state.operator_auth_settings = selected_auth_settings
    app.state.operator_clock = clock
    register_routes(app, clock=clock)

    @app.middleware("http")
    async def add_trace_id_header(
        request: Request,
        call_next: RequestResponseEndpoint,
    ) -> Response:
        """追踪开启时让调用方能用响应头定位 Jaeger trace。"""

        response = await call_next(request)
        authorization_id = getattr(request.state, "authorization_id", None)
        if authorization_id is not None:
            response.headers["X-Authorization-ID"] = str(authorization_id)
        trace_id = current_trace_id_hex()
        if trace_id is not None:
            response.headers["X-Trace-ID"] = trace_id
        return response

    selected_tracing_runtime.instrument_fastapi(app)

    register_exception_handlers(app)

    return app
