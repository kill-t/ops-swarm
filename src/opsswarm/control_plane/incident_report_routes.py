"""事故复盘和改进行动项的 HTTP 路由。"""

from collections.abc import Callable
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status

from opsswarm.control_plane.incident_report_schemas import (
    CompleteReportActionItemRequest,
    CompleteReportActionItemResponse,
    CreateIncidentReportRequest,
    CreateIncidentReportResponse,
    CreateReportActionItemRequest,
    CreateReportActionItemResponse,
    IncidentReportResponse,
    ReportActionItemEventListResponse,
    ReportActionItemEventResponse,
    ReportActionItemGovernancePageResponse,
    ReportActionItemPageResponse,
)
from opsswarm.control_plane.schemas import ApiErrorResponse
from opsswarm.follow_up.persistence import ReportActionItemStore
from opsswarm.identity.api import HumanActorDependency
from opsswarm.reports.persistence import IncidentReportStore


def get_incident_report_store(request: Request) -> IncidentReportStore:
    """从应用生命周期状态获取复盘报告仓储。"""

    store = getattr(request.app.state, "incident_report_store", None)
    if not isinstance(store, IncidentReportStore):
        raise RuntimeError("IncidentReportStore 尚未初始化")
    return store


IncidentReportStoreDependency = Annotated[
    IncidentReportStore,
    Depends(get_incident_report_store),
]


def get_report_action_item_store(request: Request) -> ReportActionItemStore:
    """从应用生命周期状态获取复盘改进行动项仓储。"""

    store = getattr(request.app.state, "report_action_item_store", None)
    if not isinstance(store, ReportActionItemStore):
        raise RuntimeError("ReportActionItemStore 尚未初始化")
    return store


ReportActionItemStoreDependency = Annotated[
    ReportActionItemStore,
    Depends(get_report_action_item_store),
]


def create_incident_report_router(clock: Callable[[], datetime]) -> APIRouter:
    router = APIRouter()

    @router.post(
        "/api/v1/incidents/{incident_id}/reports",
        response_model=CreateIncidentReportResponse,
        status_code=status.HTTP_201_CREATED,
        responses={
            status.HTTP_200_OK: {
                "model": CreateIncidentReportResponse,
                "description": "该 Incident 已有报告，幂等返回原快照",
            },
            status.HTTP_404_NOT_FOUND: {"model": ApiErrorResponse},
            status.HTTP_409_CONFLICT: {"model": ApiErrorResponse},
        },
        tags=["事故复盘"],
    )
    async def create_incident_report(
        actor_id: HumanActorDependency,
        incident_id: UUID,
        request: CreateIncidentReportRequest,
        response: Response,
        store: IncidentReportStoreDependency,
    ) -> CreateIncidentReportResponse:
        """只对已关闭事故冻结一次确定性报告，重复调用不重新生成。"""

        creation = await store.create(
            incident_id,
            expected_incident_version=request.expected_incident_version,
            generated_by_id=actor_id,
            occurred_at=clock(),
        )
        if not creation.created:
            response.status_code = status.HTTP_200_OK
        return CreateIncidentReportResponse.from_creation(creation)

    @router.get(
        "/api/v1/incidents/{incident_id}/reports/current",
        response_model=IncidentReportResponse,
        responses={status.HTTP_404_NOT_FOUND: {"model": ApiErrorResponse}},
        tags=["事故复盘"],
    )
    async def get_incident_report(
        incident_id: UUID,
        store: IncidentReportStoreDependency,
    ) -> IncidentReportResponse:
        """返回已经冻结并通过内容摘要校验的复盘报告。"""

        return IncidentReportResponse.from_stored(await store.get(incident_id))

    @router.post(
        "/api/v1/incident-reports/{report_id}/action-items",
        response_model=CreateReportActionItemResponse,
        status_code=status.HTTP_201_CREATED,
        responses={
            status.HTTP_200_OK: {
                "model": CreateReportActionItemResponse,
                "description": "相同幂等键和内容，返回原行动项",
            },
            status.HTTP_404_NOT_FOUND: {"model": ApiErrorResponse},
            status.HTTP_409_CONFLICT: {"model": ApiErrorResponse},
        },
        tags=["事故复盘"],
    )
    async def create_report_action_item(
        actor_id: HumanActorDependency,
        report_id: UUID,
        request: CreateReportActionItemRequest,
        response: Response,
        store: ReportActionItemStoreDependency,
    ) -> CreateReportActionItemResponse:
        """为已冻结报告幂等创建人工负责的结构化行动项。"""

        creation = await store.create(
            report_id,
            idempotency_key=request.idempotency_key,
            title=request.title,
            description=request.description,
            owner_id=request.owner_id,
            due_at=request.due_at,
            created_by_id=actor_id,
            occurred_at=clock(),
        )
        if not creation.created:
            response.status_code = status.HTTP_200_OK
        return CreateReportActionItemResponse.from_creation(creation)

    @router.get(
        "/api/v1/incident-reports/{report_id}/action-items",
        response_model=ReportActionItemPageResponse,
        responses={status.HTTP_404_NOT_FOUND: {"model": ApiErrorResponse}},
        tags=["事故复盘"],
    )
    async def list_report_action_items(
        report_id: UUID,
        store: ReportActionItemStoreDependency,
        limit: Annotated[int, Query(ge=1, le=200)] = 100,
    ) -> ReportActionItemPageResponse:
        """待完成优先读取报告的结构化改进行动项。"""

        return ReportActionItemPageResponse.from_page(
            await store.list_for_report(report_id, limit=limit)
        )

    @router.get(
        "/api/v1/report-action-items",
        response_model=ReportActionItemGovernancePageResponse,
        tags=["事故复盘"],
    )
    async def list_open_report_action_items(
        store: ReportActionItemStoreDependency,
        owner_id: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
        overdue_only: bool = False,
        limit: Annotated[int, Query(ge=1, le=200)] = 100,
    ) -> ReportActionItemGovernancePageResponse:
        """按服务器时间集中读取跨事故未完成行动项。"""

        return ReportActionItemGovernancePageResponse.from_page(
            await store.list_open_governance(
                as_of=clock(),
                owner_id=owner_id,
                overdue_only=overdue_only,
                limit=limit,
            )
        )

    @router.post(
        "/api/v1/report-action-items/{item_id}/actions/complete",
        response_model=CompleteReportActionItemResponse,
        responses={
            status.HTTP_404_NOT_FOUND: {"model": ApiErrorResponse},
            status.HTTP_409_CONFLICT: {"model": ApiErrorResponse},
        },
        tags=["事故复盘"],
    )
    async def complete_report_action_item(
        actor_id: HumanActorDependency,
        item_id: UUID,
        request: CompleteReportActionItemRequest,
        store: ReportActionItemStoreDependency,
    ) -> CompleteReportActionItemResponse:
        """由人工完成行动项，并原子追加不可变审计事件。"""

        return CompleteReportActionItemResponse.from_completion(
            await store.complete(
                item_id,
                expected_version=request.expected_version,
                completed_by_id=actor_id,
                completion_note=request.completion_note,
                occurred_at=clock(),
            )
        )

    @router.get(
        "/api/v1/report-action-items/{item_id}/events",
        response_model=ReportActionItemEventListResponse,
        responses={status.HTTP_404_NOT_FOUND: {"model": ApiErrorResponse}},
        tags=["事故复盘"],
    )
    async def list_report_action_item_events(
        item_id: UUID,
        store: ReportActionItemStoreDependency,
    ) -> ReportActionItemEventListResponse:
        """读取行动项从创建到完成的不可变审计时间线。"""

        events = await store.list_events(item_id)
        return ReportActionItemEventListResponse(
            item_id=item_id,
            items=tuple(ReportActionItemEventResponse.from_event(event) for event in events),
        )

    return router
