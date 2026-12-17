"""调查启动、运行详情和业务证据的 HTTP 路由。"""

from collections.abc import Callable
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from opsswarm.control_plane.investigation_schemas import (
    EvidenceBoardResponse,
    InvestigationAttemptListResponse,
    InvestigationRunResponse,
    StartInvestigationRequest,
    StartInvestigationResponse,
)
from opsswarm.control_plane.schemas import ApiErrorResponse
from opsswarm.identity.api import HumanActorDependency
from opsswarm.identity.models import OperatorAccessError
from opsswarm.incidents import ActorType, IncidentActor
from opsswarm.investigation.budget.contracts import CallBudgetPolicy
from opsswarm.investigation.budget.model_contracts import ModelBudgetPolicy
from opsswarm.investigation.budget.model_settings import ModelBudgetSettings
from opsswarm.investigation.handoff.contracts import TerminalHandoffRecord
from opsswarm.investigation.persistence import InvestigationStore
from opsswarm.investigation.settings import ModelIdentitySettings, ModelPricingSettings
from opsswarm.investigation.tasks.errors import TaskFactConflict
from opsswarm.observability import capture_current_trace_context


def get_investigation_store(request: Request) -> InvestigationStore:
    """从应用生命周期状态获取调查仓储。"""

    store = getattr(request.app.state, "investigation_store", None)
    if not isinstance(store, InvestigationStore):
        raise RuntimeError("InvestigationStore 尚未初始化")
    return store


InvestigationStoreDependency = Annotated[InvestigationStore, Depends(get_investigation_store)]


def _deployment_model_budget(call_budget: CallBudgetPolicy) -> ModelBudgetPolicy:
    try:
        profile = ModelBudgetSettings().to_profile(
            ModelIdentitySettings(), ModelPricingSettings().to_pricing()
        )
        if profile is not None and profile.structured_output_method == "function_calling":
            # 较小模型窗口也需要给输出和序列化误差留下空间。
            window = profile.context_window_tokens
            margin = min(1024, window // 8)
            output_limit = min(4096, window // 4)
            policy = ModelBudgetPolicy(
                profile=profile,
                safety_margin_tokens=margin,
                max_output_tokens_per_call=output_limit,
                max_input_tokens_per_call=min(24000, window - margin - output_limit),
            )
            # 账本按预留上限计入承诺用量。让单次预留与整个运行的次数和总额相容。
            output_share = policy.max_output_tokens // call_budget.max_model_calls
            return policy.model_copy(
                update={"max_output_tokens_per_call": min(output_limit, output_share)}
            )
    except ValidationError:
        # 配置值可能含环境细节，公开响应只给出稳定错误。
        pass
    raise OperatorAccessError(
        "investigation_model_budget_unavailable",
        "部署尚未配置可用的调查模型预算，请联系环境维护人员。",
        503,
    )


def create_investigation_router(clock: Callable[[], datetime]) -> APIRouter:
    router = APIRouter()

    @router.post(
        "/api/v1/incidents/{incident_id}/actions/start-investigation",
        response_model=StartInvestigationResponse,
        responses={
            status.HTTP_404_NOT_FOUND: {"model": ApiErrorResponse},
            status.HTTP_409_CONFLICT: {"model": ApiErrorResponse},
            status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ApiErrorResponse},
        },
        tags=["事故动作"],
    )
    async def start_investigation(
        actor_id: HumanActorDependency,
        incident_id: UUID,
        request: StartInvestigationRequest,
        store: InvestigationStoreDependency,
    ) -> StartInvestigationResponse:
        call_budget = request.call_budget
        model_budget = request.model_budget
        if model_budget == "deployment":
            call_budget = call_budget or CallBudgetPolicy()
            model_budget = _deployment_model_budget(call_budget)
        started = await store.start_investigation(
            incident_id,
            expected_version=request.expected_version,
            occurred_at=clock(),
            actor=IncidentActor(actor_type=ActorType.HUMAN, actor_id=actor_id),
            reason=request.reason,
            mode=request.mode,
            workflow_version=request.workflow_version,
            call_budget=call_budget,
            model_budget=model_budget,
            context_policy_version=request.context_policy_version,
            evidence_read_policy=request.evidence_read_policy,
            review_evidence_policy=request.review_evidence_policy,
            repeat_read_hint_policy=request.repeat_read_hint_policy,
            coordination_policy=request.coordination_policy,
            coordination_experience_policy_version=(request.coordination_experience_policy_version),
            data_source_mode=request.data_source_mode,
            trace_context=capture_current_trace_context(),
        )
        return StartInvestigationResponse.from_started(started)

    @router.get(
        "/api/v1/investigations/{run_id}",
        response_model=InvestigationRunResponse,
        responses={status.HTTP_404_NOT_FOUND: {"model": ApiErrorResponse}},
        tags=["调查"],
    )
    async def get_investigation_run(
        run_id: UUID,
        store: InvestigationStoreDependency,
    ) -> InvestigationRunResponse:
        return InvestigationRunResponse.from_stored(await store.get_run(run_id))

    @router.get(
        "/api/v1/investigations/{run_id}/attempts",
        response_model=InvestigationAttemptListResponse,
        responses={status.HTTP_404_NOT_FOUND: {"model": ApiErrorResponse}},
        tags=["调查"],
    )
    async def list_investigation_attempts(
        run_id: UUID,
        store: InvestigationStoreDependency,
    ) -> InvestigationAttemptListResponse:
        """只读返回 Worker 尝试、Token、费用和稳定失败分类。"""

        return InvestigationAttemptListResponse.from_stored(
            run_id,
            await store.list_attempts(run_id),
        )

    @router.get(
        "/api/v1/investigations/{run_id}/terminal-handoff",
        response_model=TerminalHandoffRecord | None,
        responses={404: {"model": ApiErrorResponse}, 409: {"model": ApiErrorResponse}},
        tags=["调查"],
    )
    async def get_terminal_handoff(
        run_id: UUID,
        store: InvestigationStoreDependency,
    ) -> TerminalHandoffRecord | None | JSONResponse:
        """查询等待阶段及终端引用；未交接返回 null，不生成推断事实。"""

        try:
            return await store.get_terminal_handoff(run_id)
        except TaskFactConflict as error:
            return JSONResponse(
                status_code=409,
                content=ApiErrorResponse(
                    error_code=error.code,
                    message=str(error),
                ).model_dump(mode="json"),
            )

    @router.get(
        "/api/v1/investigations/{run_id}/evidence-board",
        response_model=EvidenceBoardResponse,
        responses={status.HTTP_404_NOT_FOUND: {"model": ApiErrorResponse}},
        tags=["调查"],
    )
    async def get_evidence_board(
        run_id: UUID,
        store: InvestigationStoreDependency,
    ) -> EvidenceBoardResponse:
        """返回业务库中的证据事实，不直接读取 LangGraph checkpoint。"""

        return EvidenceBoardResponse.from_stored(await store.get_evidence_board(run_id))

    return router
