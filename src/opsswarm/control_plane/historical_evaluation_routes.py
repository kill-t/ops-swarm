"""历史评测运行与模型尝试的只读 HTTP 路由。"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status

from opsswarm.control_plane.historical_evaluation_schemas import (
    EvaluationAttemptPageResponse,
    EvaluationAttemptResponse,
    EvaluationRunPageResponse,
    EvaluationRunResponse,
)
from opsswarm.control_plane.schemas import ApiErrorResponse
from opsswarm.evaluation.persistence import EvaluationStore


def get_evaluation_store(request: Request) -> EvaluationStore:
    """从应用生命周期状态获取只读评测仓储。"""

    store = getattr(request.app.state, "evaluation_store", None)
    if not isinstance(store, EvaluationStore):
        raise RuntimeError("EvaluationStore 尚未初始化")
    return store


EvaluationStoreDependency = Annotated[EvaluationStore, Depends(get_evaluation_store)]


def create_historical_evaluation_router() -> APIRouter:
    router = APIRouter()

    @router.get(
        "/api/v1/evaluation-attempts",
        response_model=EvaluationAttemptPageResponse,
        tags=["评测"],
    )
    async def list_evaluation_attempts(
        store: EvaluationStoreDependency,
        before_sequence: Annotated[int | None, Query(ge=1)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ) -> EvaluationAttemptPageResponse:
        """只读查询真实模型尝试，不允许 HTTP 接口触发付费调用。"""

        return EvaluationAttemptPageResponse.from_page(
            await store.list_attempts(limit=limit, before_sequence=before_sequence)
        )

    @router.get(
        "/api/v1/evaluation-attempts/{attempt_id}",
        response_model=EvaluationAttemptResponse,
        responses={status.HTTP_404_NOT_FOUND: {"model": ApiErrorResponse}},
        tags=["评测"],
    )
    async def get_evaluation_attempt(
        attempt_id: UUID,
        store: EvaluationStoreDependency,
    ) -> EvaluationAttemptResponse:
        """读取一次调用的预算、Token、结果或稳定失败分类。"""

        return EvaluationAttemptResponse.from_stored(await store.get_attempt(attempt_id))

    @router.get(
        "/api/v1/evaluation-runs",
        response_model=EvaluationRunPageResponse,
        tags=["评测"],
    )
    async def list_evaluation_runs(
        store: EvaluationStoreDependency,
        before_sequence: Annotated[int | None, Query(ge=1)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ) -> EvaluationRunPageResponse:
        """读取已由离线命令持久化的评测历史，不触发新评测。"""

        return EvaluationRunPageResponse.from_page(
            await store.list_runs(limit=limit, before_sequence=before_sequence)
        )

    @router.get(
        "/api/v1/evaluation-runs/{run_id}",
        response_model=EvaluationRunResponse,
        responses={status.HTTP_404_NOT_FOUND: {"model": ApiErrorResponse}},
        tags=["评测"],
    )
    async def get_evaluation_run(
        run_id: UUID,
        store: EvaluationStoreDependency,
    ) -> EvaluationRunResponse:
        """返回数据集版本、完整逐场景结果和聚合对照。"""

        return EvaluationRunResponse.from_run(await store.get_run(run_id))

    return router
