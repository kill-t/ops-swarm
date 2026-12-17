"""可信候选审批请求记录与命令审计只读查询的HTTP转换。"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from opsswarm.approval.reinvestigation_candidate.contracts import (
    ReflowRequestAuditPage,
    ReflowRequestView,
)
from opsswarm.approval.reinvestigation_candidate.queries import ReflowApprovalQueries


def get_queries(request: Request) -> ReflowApprovalQueries:
    queries = getattr(request.app.state, "reflow_approval_queries", None)
    if not isinstance(queries, ReflowApprovalQueries):
        raise RuntimeError("ReflowApprovalQueries 尚未初始化")
    return queries


QueriesDependency = Annotated[ReflowApprovalQueries, Depends(get_queries)]


def create_reflow_approval_router() -> APIRouter:
    router = APIRouter(
        prefix="/api/v1/investigations/{run_id}/reinvestigation-candidate/action-plan/approval-request",
        tags=["候选审批请求"],
    )

    @router.get("/commands")
    async def list_reinvestigation_approval_commands(
        run_id: UUID,
        response: Response,
        queries: QueriesDependency,
        after_cursor: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ) -> ReflowRequestAuditPage:
        response.headers["Cache-Control"] = "no-store"
        return await queries.list_commands(run_id, run_id, after_cursor=after_cursor, limit=limit)

    @router.get("")
    async def get_reinvestigation_approval_request(
        run_id: UUID, response: Response, queries: QueriesDependency
    ) -> ReflowRequestView:
        response.headers["Cache-Control"] = "no-store"
        return await queries.get(run_id, run_id)

    return router
