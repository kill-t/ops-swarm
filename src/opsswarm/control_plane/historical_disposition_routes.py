"""历史处置的计划、审批、执行和验证只读路由。"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status

from opsswarm.approval.persistence import ApprovalRequestStore
from opsswarm.control_plane.historical_disposition_schemas import (
    ActionPlanResponse,
    ApprovalRequestResponse,
    OperationExecutionResponse,
    VerificationRunResponse,
    VerificationWorkItemResponse,
)
from opsswarm.control_plane.schemas import ApiErrorResponse
from opsswarm.execution.persistence import OperationExecutionStore
from opsswarm.planning.persistence import ActionPlanStore
from opsswarm.verification.persistence import VerificationStore


def get_action_plan_store(request: Request) -> ActionPlanStore:
    """从应用生命周期状态获取处置计划仓储。"""

    store = getattr(request.app.state, "action_plan_store", None)
    if not isinstance(store, ActionPlanStore):
        raise RuntimeError("ActionPlanStore 尚未初始化")
    return store


ActionPlanStoreDependency = Annotated[ActionPlanStore, Depends(get_action_plan_store)]


def get_approval_request_store(request: Request) -> ApprovalRequestStore:
    """从应用生命周期状态获取审批请求仓储。"""

    store = getattr(request.app.state, "approval_request_store", None)
    if not isinstance(store, ApprovalRequestStore):
        raise RuntimeError("ApprovalRequestStore 尚未初始化")
    return store


ApprovalRequestStoreDependency = Annotated[
    ApprovalRequestStore,
    Depends(get_approval_request_store),
]


def get_operation_execution_store(request: Request) -> OperationExecutionStore:
    """从应用生命周期状态获取确定性执行服务。"""

    store = getattr(request.app.state, "operation_execution_store", None)
    if not isinstance(store, OperationExecutionStore):
        raise RuntimeError("OperationExecutionStore 尚未初始化")
    return store


OperationExecutionStoreDependency = Annotated[
    OperationExecutionStore,
    Depends(get_operation_execution_store),
]


def get_verification_store(request: Request) -> VerificationStore:
    """从应用生命周期状态获取确定性恢复验证服务。"""

    store = getattr(request.app.state, "verification_store", None)
    if not isinstance(store, VerificationStore):
        raise RuntimeError("VerificationStore 尚未初始化")
    return store


VerificationStoreDependency = Annotated[
    VerificationStore,
    Depends(get_verification_store),
]


def create_historical_disposition_router() -> APIRouter:
    router = APIRouter()

    @router.get(
        "/api/v1/investigations/{run_id}/action-plans/current",
        response_model=ActionPlanResponse,
        responses={status.HTTP_404_NOT_FOUND: {"model": ApiErrorResponse}},
        tags=["处置计划"],
    )
    async def get_current_action_plan(
        run_id: UUID,
        store: ActionPlanStoreDependency,
    ) -> ActionPlanResponse:
        return ActionPlanResponse.from_stored(await store.get_current(run_id))

    @router.get(
        "/api/v1/approval-requests/{request_id}",
        response_model=ApprovalRequestResponse,
        responses={
            status.HTTP_404_NOT_FOUND: {"model": ApiErrorResponse},
            status.HTTP_409_CONFLICT: {"model": ApiErrorResponse},
        },
        tags=["审批"],
    )
    async def get_approval_request(
        request_id: UUID,
        store: ApprovalRequestStoreDependency,
    ) -> ApprovalRequestResponse:
        return ApprovalRequestResponse.from_stored(await store.get(request_id))

    @router.get(
        "/api/v1/operation-executions/{execution_id}",
        response_model=OperationExecutionResponse,
        responses={status.HTTP_404_NOT_FOUND: {"model": ApiErrorResponse}},
        tags=["受控执行"],
    )
    async def get_operation_execution(
        execution_id: UUID,
        store: OperationExecutionStoreDependency,
    ) -> OperationExecutionResponse:
        return OperationExecutionResponse.from_stored(await store.get(execution_id))

    @router.get(
        "/api/v1/verification-runs/{run_id}",
        response_model=VerificationRunResponse,
        responses={status.HTTP_404_NOT_FOUND: {"model": ApiErrorResponse}},
        tags=["恢复验证"],
    )
    async def get_verification_run(
        run_id: UUID,
        store: VerificationStoreDependency,
    ) -> VerificationRunResponse:
        return VerificationRunResponse.from_stored(await store.get(run_id))

    @router.get(
        "/api/v1/verification-runs/{run_id}/work-item",
        response_model=VerificationWorkItemResponse,
        responses={status.HTTP_404_NOT_FOUND: {"model": ApiErrorResponse}},
        tags=["恢复验证"],
    )
    async def get_verification_work_item(
        run_id: UUID,
        store: VerificationStoreDependency,
    ) -> VerificationWorkItemResponse:
        """只读返回下一次采样时间、领取状态和有限错误。"""

        return VerificationWorkItemResponse.from_stored(await store.get_work_item(run_id))

    return router
