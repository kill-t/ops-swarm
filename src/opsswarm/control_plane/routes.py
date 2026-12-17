"""控制面业务路由注册及基础接口装配。"""

from collections.abc import Callable
from datetime import datetime

from fastapi import APIRouter, FastAPI, status

from opsswarm.approval.candidate.api import create_candidate_approval_router
from opsswarm.approval.conditions.api import create_condition_approval_router
from opsswarm.approval.decision.api import create_candidate_decision_router
from opsswarm.approval.reinvestigation_candidate.api import create_reflow_approval_router
from opsswarm.approval.reinvestigation_decision.api import create_reflow_approval_decision_router
from opsswarm.control_plane.collaboration import create_collaboration_navigation_router
from opsswarm.control_plane.historical_disposition_routes import (
    create_historical_disposition_router,
)
from opsswarm.control_plane.historical_evaluation_routes import create_historical_evaluation_router
from opsswarm.control_plane.incident_report_routes import create_incident_report_router
from opsswarm.control_plane.incident_routes import create_incident_router
from opsswarm.control_plane.investigation_routes import create_investigation_router
from opsswarm.control_plane.schemas import ApiErrorResponse, HealthResponse
from opsswarm.control_plane.workbench_routes import create_workbench_router
from opsswarm.execution.candidate.api import create_candidate_preflight_router
from opsswarm.execution.conditions.api import create_candidate_condition_router
from opsswarm.execution.release.api import create_candidate_release_router
from opsswarm.execution.release_jobs.api import create_release_execution_router
from opsswarm.experience.api import create_experience_router
from opsswarm.experience.lifecycle_api import create_experience_lifecycle_router
from opsswarm.experience.replacement_api import create_experience_replacement_router
from opsswarm.experience.review_api import create_experience_review_router
from opsswarm.identity.api import create_identity_router
from opsswarm.incidents.convergence.api import create_candidate_incident_convergence_router
from opsswarm.investigation.budget.api import create_call_budget_router
from opsswarm.investigation.candidate.api import create_candidate_router
from opsswarm.investigation.context.evidence_api import create_context_evidence_router
from opsswarm.investigation.human_prepare.api import create_human_preparation_router
from opsswarm.investigation.human_review.api import create_human_review_router
from opsswarm.investigation.human_wait.api import create_human_wait_router
from opsswarm.investigation.qa.api import create_question_router
from opsswarm.investigation.reinvestigation.api import create_candidate_reinvestigation_router
from opsswarm.investigation.reinvestigation_candidate.api import create_reflow_candidate_router
from opsswarm.investigation.reinvestigation_coordination.api import create_reflow_router
from opsswarm.investigation.reinvestigation_dispatch.api import create_dispatch_router
from opsswarm.investigation.reinvestigation_execution.api import create_execution_router
from opsswarm.investigation.reinvestigation_review.api import create_reflow_review_router
from opsswarm.investigation.reinvestigation_routing.api import create_reflow_routing_router
from opsswarm.investigation.reinvestigation_synthesis.api import create_reflow_synthesis_router
from opsswarm.investigation.settlement.api import create_candidate_settlement_router
from opsswarm.investigation.tasks.api import create_collaboration_router
from opsswarm.planning.candidate.api import create_candidate_plan_router
from opsswarm.planning.reinvestigation_candidate.api import create_reflow_plan_router
from opsswarm.verification.candidate.api import create_candidate_recovery_router

Clock = Callable[[], datetime]


def _create_base_router(clock: Clock) -> APIRouter:
    """为基础路由注入时钟并声明原参数错误响应。"""

    router = APIRouter(
        responses={
            status.HTTP_422_UNPROCESSABLE_CONTENT: {
                "model": ApiErrorResponse,
                "description": "请求参数或领域输入校验失败",
            }
        }
    )

    @router.get("/health", response_model=HealthResponse, tags=["系统"])
    async def get_health() -> HealthResponse:
        return HealthResponse()

    router.include_router(create_incident_router(clock))
    router.include_router(create_investigation_router(clock))
    router.include_router(create_incident_report_router(clock))
    router.include_router(create_workbench_router())
    router.include_router(create_historical_disposition_router())
    router.include_router(create_historical_evaluation_router())
    return router


def register_routes(app: FastAPI, *, clock: Clock) -> None:
    """按现行顺序注册业务路由，服务依赖由应用状态提供。"""

    app.include_router(create_human_wait_router())
    app.include_router(create_human_preparation_router())
    app.include_router(create_human_review_router())
    app.include_router(create_candidate_router())
    app.include_router(create_condition_approval_router())
    app.include_router(create_candidate_release_router())
    app.include_router(create_release_execution_router())
    app.include_router(create_candidate_recovery_router())
    app.include_router(create_candidate_settlement_router())
    app.include_router(create_candidate_incident_convergence_router())
    app.include_router(create_candidate_reinvestigation_router())
    app.include_router(create_reflow_router())
    app.include_router(create_dispatch_router())
    app.include_router(create_execution_router())
    app.include_router(create_reflow_synthesis_router())
    app.include_router(create_reflow_candidate_router())
    app.include_router(create_reflow_review_router())
    app.include_router(create_reflow_routing_router())
    app.include_router(create_candidate_condition_router())
    app.include_router(create_candidate_preflight_router())
    app.include_router(create_candidate_decision_router())
    app.include_router(create_reflow_approval_router())
    app.include_router(create_reflow_approval_decision_router())
    app.include_router(create_candidate_approval_router())
    app.include_router(create_reflow_plan_router())
    app.include_router(create_candidate_plan_router())
    app.include_router(create_identity_router())
    app.include_router(create_collaboration_navigation_router())
    app.include_router(create_experience_router())
    app.include_router(create_experience_review_router())
    app.include_router(create_experience_lifecycle_router())
    app.include_router(create_experience_replacement_router())
    app.include_router(_create_base_router(clock))
    app.include_router(create_collaboration_router())
    app.include_router(create_question_router())
    app.include_router(create_call_budget_router())
    app.include_router(create_context_evidence_router())
