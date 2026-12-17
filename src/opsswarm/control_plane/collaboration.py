"""将可信协作台的只读导航暴露给事故详情。"""

from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from opsswarm.control_plane.schemas import ApiErrorResponse
from opsswarm.database import Database
from opsswarm.investigation.collaboration_navigation import (
    CollaborationNavigation,
    read_collaboration_navigation,
)
from opsswarm.investigation.review.reads import ReviewEvidenceReads, load_review_evidence_reads
from opsswarm.investigation.review.recovery_trace import (
    ReviewRecoveryTrace,
    read_review_recovery_trace,
)
from opsswarm.investigation.tasks.errors import TaskFactConflict
from opsswarm.investigation.technical_trace import InvestigationTechnicalTrace, read_technical_trace


def create_collaboration_navigation_router() -> APIRouter:
    router = APIRouter()

    @router.get(
        "/api/v1/incidents/{incident_id}/collaboration-navigation",
        response_model=CollaborationNavigation | None,
        responses={409: {"model": ApiErrorResponse}},
    )
    async def get_collaboration_navigation(
        incident_id: UUID, request: Request, response: Response
    ) -> CollaborationNavigation | JSONResponse | None:
        response.headers["Cache-Control"] = "no-store"
        database = getattr(request.app.state, "database", None)
        if not isinstance(database, Database):
            raise HTTPException(status_code=503, detail="协作台数据源尚未初始化")
        try:
            return await read_collaboration_navigation(database.session_factory, incident_id)
        except TaskFactConflict as error:
            return JSONResponse(
                status_code=409,
                content=ApiErrorResponse(error_code=error.code, message=str(error)).model_dump(
                    mode="json"
                ),
            )

    @router.get(
        "/api/v1/investigations/{run_id}/collaboration/reviews/{review_id}/evidence-reads",
        response_model=ReviewEvidenceReads,
        responses={404: {"model": ApiErrorResponse}, 409: {"model": ApiErrorResponse}},
    )
    async def get_review_evidence_reads(
        run_id: UUID, review_id: UUID, request: Request, response: Response
    ) -> ReviewEvidenceReads | JSONResponse:
        response.headers["Cache-Control"] = "no-store"
        database = getattr(request.app.state, "database", None)
        if not isinstance(database, Database):
            raise HTTPException(status_code=503, detail="协作台数据源尚未初始化")
        try:
            return await load_review_evidence_reads(database.session_factory, run_id, review_id)
        except TaskFactConflict as error:
            return JSONResponse(
                status_code=404 if error.code == "hypothesis_review_not_found" else 409,
                content=ApiErrorResponse(error_code=error.code, message=str(error)).model_dump(
                    mode="json"
                ),
            )

    @router.get(
        "/api/v1/investigations/{run_id}/collaboration/review-recovery",
        response_model=ReviewRecoveryTrace | None,
        responses={404: {"model": ApiErrorResponse}, 409: {"model": ApiErrorResponse}},
    )
    async def get_review_recovery_trace(
        run_id: UUID, request: Request, response: Response
    ) -> ReviewRecoveryTrace | JSONResponse | None:
        response.headers["Cache-Control"] = "no-store"
        database = getattr(request.app.state, "database", None)
        if not isinstance(database, Database):
            raise HTTPException(status_code=503, detail="协作台数据源尚未初始化")
        try:
            return await read_review_recovery_trace(database.session_factory, run_id)
        except TaskFactConflict as error:
            return JSONResponse(
                status_code=409,
                content=ApiErrorResponse(error_code=error.code, message=str(error)).model_dump(
                    mode="json"
                ),
            )

    @router.get(
        "/api/v1/investigations/{run_id}/collaboration/technical-trace",
        response_model=InvestigationTechnicalTrace,
        responses={404: {"model": ApiErrorResponse}},
    )
    async def export_investigation_technical_trace(
        run_id: UUID, request: Request, response: Response
    ) -> InvestigationTechnicalTrace:
        database = getattr(request.app.state, "database", None)
        if not isinstance(database, Database):
            raise HTTPException(status_code=503, detail="协作台数据源尚未初始化")
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Disposition"] = (
            f'attachment; filename="technical-trace-{run_id}.json"'
        )
        return await read_technical_trace(database.session_factory, run_id)

    return router
