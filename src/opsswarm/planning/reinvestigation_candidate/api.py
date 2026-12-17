"""可信候选草案记录与命令审计只读查询的HTTP转换。"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from opsswarm.planning.reinvestigation_candidate.contracts import (
    ReflowPlanAuditPage,
    ReflowPlanView,
)
from opsswarm.planning.reinvestigation_candidate.queries import ReflowPlanQueries


def get_queries(request: Request) -> ReflowPlanQueries:
    queries = getattr(request.app.state, "reflow_plan_queries", None)
    if not isinstance(queries, ReflowPlanQueries):
        raise RuntimeError("ReflowPlanQueries 尚未初始化")
    return queries


QueriesDependency = Annotated[ReflowPlanQueries, Depends(get_queries)]


def create_reflow_plan_router() -> APIRouter:
    router = APIRouter(
        prefix="/api/v1/investigations/{run_id}/reinvestigation-candidate/action-plan",
        tags=["候选计划"],
    )

    @router.get("/commands")
    async def list_reinvestigation_candidate_plan_commands(
        run_id: UUID,
        response: Response,
        queries: QueriesDependency,
        after_cursor: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ) -> ReflowPlanAuditPage:
        response.headers["Cache-Control"] = "no-store"
        return await queries.list_commands(run_id, run_id, after_cursor=after_cursor, limit=limit)

    @router.get("")
    async def get_reinvestigation_candidate_plan(
        run_id: UUID, response: Response, queries: QueriesDependency
    ) -> ReflowPlanView:
        response.headers["Cache-Control"] = "no-store"
        return await queries.get(run_id, run_id)

    return router
