"""可信事故问答，只开放本操作者自己的会话。"""

import os
from typing import cast
from uuid import UUID

from fastapi import APIRouter, Request, Response

from opsswarm.database import Database
from opsswarm.identity.models import OperatorAccessError, OperatorPrincipal
from opsswarm.investigation.qa.contracts import AskQuestion, Turn
from opsswarm.investigation.qa.store import QuestionError, QuestionStore

PATH = "/api/v1/incidents/{incident_id}/investigations/{run_id}/questions"


def _store(request: Request, response: Response) -> tuple[QuestionStore, OperatorPrincipal]:
    response.headers["Cache-Control"] = "no-store"
    if os.environ.get("OPSSWARM_INCIDENT_QA_ENABLED", "").lower() != "true":
        raise OperatorAccessError("question_unavailable", "当前部署未启用事故问答。", 503)
    database = request.app.state.database
    assert isinstance(database, Database)
    return QuestionStore(database.session_factory), cast(
        OperatorPrincipal, request.state.operator_principal
    )


def create_question_router() -> APIRouter:
    router = APIRouter(tags=["事故问答"])

    @router.get(PATH)
    async def list_incident_questions(
        incident_id: UUID,
        run_id: UUID,
        request: Request,
        response: Response,
    ) -> list[Turn]:
        store, principal = _store(request, response)
        try:
            return await store.list_turns(incident_id, run_id, principal.subject_id)
        except QuestionError as error:
            raise OperatorAccessError(error.code, str(error), error.status) from None

    @router.post(PATH, status_code=202)
    async def submit_incident_question(
        incident_id: UUID,
        run_id: UUID,
        ask: AskQuestion,
        request: Request,
        response: Response,
    ) -> Turn:
        store, principal = _store(request, response)
        try:
            return await store.admit(
                incident_id, run_id, principal.subject_id, principal.expires_at, ask
            )
        except QuestionError as error:
            raise OperatorAccessError(error.code, str(error), error.status) from None

    return router
