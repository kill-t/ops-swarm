"""可信跨事故工作台读取入口。"""

from typing import Annotated, cast

from fastapi import APIRouter, Query, Request, Response

from opsswarm.control_plane.workbench_queries import Workbench, read_workbench
from opsswarm.database import Database
from opsswarm.identity.models import OperatorPrincipal


def create_workbench_router() -> APIRouter:
    router = APIRouter(tags=["跨事故工作台"])

    @router.get("/api/v1/workbench")
    async def get_workbench(
        request: Request,
        response: Response,
        days: Annotated[int, Query(ge=1, le=90)] = 7,
        before: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
    ) -> Workbench:
        response.headers["Cache-Control"] = "no-store"
        database = cast(Database, request.app.state.database)
        principal = cast(OperatorPrincipal, request.state.operator_principal)
        return await read_workbench(database.session_factory, principal, days=days, before=before)

    return router
