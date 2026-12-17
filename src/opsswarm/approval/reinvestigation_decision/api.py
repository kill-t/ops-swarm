"""可信候选审批决定记录与命令审计只读查询的HTTP转换。"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from opsswarm.approval.reinvestigation_decision.contracts import (
    ReflowDecisionAuditPage,
    ReflowDecisionView,
)
from opsswarm.approval.reinvestigation_decision.queries import ReflowApprovalDecisionQueries


def get_queries(request: Request) -> ReflowApprovalDecisionQueries:
    queries = getattr(request.app.state, "reflow_approval_decision_queries", None)
    if not isinstance(queries, ReflowApprovalDecisionQueries):
        raise RuntimeError("ReflowApprovalDecisionQueries 尚未初始化")
    return queries


QueriesDependency = Annotated[ReflowApprovalDecisionQueries, Depends(get_queries)]


def create_reflow_approval_decision_router() -> APIRouter:
    router = APIRouter(
        prefix="/api/v1/investigations/{run_id}/reinvestigation-candidate/action-plan/approval-request/decision",
        tags=["候选审批决定"],
    )

    @router.get("/commands")
    async def list_reinvestigation_approval_decision_commands(
        run_id: UUID,
        response: Response,
        queries: QueriesDependency,
        after_cursor: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ) -> ReflowDecisionAuditPage:
        response.headers["Cache-Control"] = "no-store"
        return await queries.list_commands(run_id, run_id, after_cursor=after_cursor, limit=limit)

    @router.get("")
    async def get_reinvestigation_approval_decision(
        run_id: UUID, response: Response, queries: QueriesDependency
    ) -> ReflowDecisionView:
        response.headers["Cache-Control"] = "no-store"
        return await queries.get(run_id, run_id)

    return router
