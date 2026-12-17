"""告警接收、事故状态、作战室和时间线的 HTTP 路由。"""

from collections.abc import Callable
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status
from fastapi.responses import StreamingResponse

from opsswarm.control_plane.incident_schemas import (
    AlertIngestionResponse,
    AlertRequest,
    CloseIncidentRequest,
    IncidentEventPageResponse,
    IncidentEventResponse,
    IncidentPageResponse,
    IncidentResponse,
    IncidentWorkroomResponse,
)
from opsswarm.control_plane.schemas import ApiErrorResponse
from opsswarm.control_plane.sse import IncidentEventStream
from opsswarm.identity.api import HumanActorDependency
from opsswarm.incidents import ActorType, IncidentAction, IncidentActor, IncidentStatus
from opsswarm.incidents.persistence import IncidentStore
from opsswarm.workroom import WorkroomStore


def get_incident_store(request: Request) -> IncidentStore:
    """从应用生命周期状态获取仓储。"""

    store = getattr(request.app.state, "incident_store", None)
    if not isinstance(store, IncidentStore):
        raise RuntimeError("IncidentStore 尚未初始化")
    return store


IncidentStoreDependency = Annotated[IncidentStore, Depends(get_incident_store)]


def get_workroom_store(request: Request) -> WorkroomStore:
    """从应用生命周期状态获取只读作战室投影仓储。"""

    store = getattr(request.app.state, "workroom_store", None)
    if not isinstance(store, WorkroomStore):
        raise RuntimeError("WorkroomStore 尚未初始化")
    return store


WorkroomStoreDependency = Annotated[WorkroomStore, Depends(get_workroom_store)]


def create_incident_router(clock: Callable[[], datetime]) -> APIRouter:
    router = APIRouter()

    @router.post(
        "/api/v1/alerts",
        response_model=AlertIngestionResponse,
        status_code=status.HTTP_201_CREATED,
        responses={
            status.HTTP_200_OK: {
                "model": AlertIngestionResponse,
                "description": "完全重复告警，返回原接收结果",
            },
        },
        tags=["告警"],
    )
    async def ingest_alert(
        request: AlertRequest,
        response: Response,
        store: IncidentStoreDependency,
    ) -> AlertIngestionResponse:
        result = await store.ingest_alert(request.to_submission(ingested_at=clock()))
        if result.deduplicated:
            response.status_code = status.HTTP_200_OK
        return AlertIngestionResponse.from_result(result)

    @router.get(
        "/api/v1/incidents",
        response_model=IncidentPageResponse,
        tags=["事故"],
    )
    async def list_incidents(
        store: IncidentStoreDependency,
        incident_status: Annotated[IncidentStatus | None, Query(alias="status")] = None,
        before_display_number: Annotated[int | None, Query(ge=1)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ) -> IncidentPageResponse:
        records = await store.list_incidents(
            status=incident_status,
            before_display_number=before_display_number,
            limit=limit + 1,
        )
        visible_records = records[:limit]
        has_more = len(records) > limit
        next_cursor = visible_records[-1].display_number if has_more else None
        return IncidentPageResponse(
            items=[IncidentResponse.from_stored(record) for record in visible_records],
            next_before_display_number=next_cursor,
        )

    @router.get(
        "/api/v1/incidents/{incident_id}",
        response_model=IncidentResponse,
        responses={status.HTTP_404_NOT_FOUND: {"model": ApiErrorResponse}},
        tags=["事故"],
    )
    async def get_incident(
        incident_id: UUID,
        store: IncidentStoreDependency,
    ) -> IncidentResponse:
        return IncidentResponse.from_stored(await store.get_incident(incident_id))

    @router.get(
        "/api/v1/incidents/{incident_id}/workroom",
        response_model=IncidentWorkroomResponse,
        responses={status.HTTP_404_NOT_FOUND: {"model": ApiErrorResponse}},
        tags=["事故"],
    )
    async def get_incident_workroom(
        incident_id: UUID,
        store: WorkroomStoreDependency,
    ) -> IncidentWorkroomResponse:
        """一次读取最近调查及其后续处置链路，不触发任何状态变化。"""

        return IncidentWorkroomResponse.from_snapshot(await store.get_snapshot(incident_id))

    @router.post(
        "/api/v1/incidents/{incident_id}/actions/close",
        response_model=IncidentResponse,
        responses={
            status.HTTP_404_NOT_FOUND: {"model": ApiErrorResponse},
            status.HTTP_409_CONFLICT: {"model": ApiErrorResponse},
        },
        tags=["事故动作"],
    )
    async def close_incident(
        actor_id: HumanActorDependency,
        incident_id: UUID,
        request: CloseIncidentRequest,
        store: IncidentStoreDependency,
    ) -> IncidentResponse:
        """仅允许工程师关闭已经确认恢复的 Incident。"""

        stored = await store.transition(
            incident_id,
            action=IncidentAction.CLOSE,
            expected_version=request.expected_version,
            occurred_at=clock(),
            actor=IncidentActor(actor_type=ActorType.HUMAN, actor_id=actor_id),
            reason=request.reason,
        )
        return IncidentResponse.from_stored(stored)

    @router.get(
        "/api/v1/incidents/{incident_id}/events",
        response_model=IncidentEventPageResponse,
        responses={status.HTTP_404_NOT_FOUND: {"model": ApiErrorResponse}},
        tags=["事故时间线"],
    )
    async def list_incident_events(
        incident_id: UUID,
        store: IncidentStoreDependency,
        after_cursor: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=100)] = 100,
    ) -> IncidentEventPageResponse:
        records = await store.list_events(
            incident_id,
            after_cursor=after_cursor,
            limit=limit + 1,
        )
        visible_records = records[:limit]
        has_more = len(records) > limit
        next_cursor = visible_records[-1].cursor if has_more else None
        return IncidentEventPageResponse(
            items=[IncidentEventResponse.from_stored(record) for record in visible_records],
            next_after_cursor=next_cursor,
        )

    @router.get(
        "/api/v1/incidents/{incident_id}/stream",
        response_class=StreamingResponse,
        responses={
            status.HTTP_200_OK: {
                "description": "支持 Last-Event-ID 断线重放的 SSE 时间线",
                "content": {"text/event-stream": {"schema": {"type": "string"}}},
            },
            status.HTTP_404_NOT_FOUND: {"model": ApiErrorResponse},
        },
        tags=["事故时间线"],
    )
    async def stream_incident_events(
        incident_id: UUID,
        request: Request,
        store: IncidentStoreDependency,
        last_event_id: Annotated[
            int | None,
            Header(alias="Last-Event-ID", ge=0),
        ] = None,
    ) -> StreamingResponse:
        """连接前确认 Incident 存在，随后只推送已经落库的事件。"""

        await store.get_incident(incident_id)
        stream = IncidentEventStream(store)
        return StreamingResponse(
            stream.stream(
                incident_id,
                after_cursor=last_event_id if last_event_id is not None else 0,
                is_disconnected=request.is_disconnected,
            ),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    return router
