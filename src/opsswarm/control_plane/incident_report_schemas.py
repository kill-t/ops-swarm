"""事故复盘与行动项的 HTTP 请求、响应及转换。"""

from datetime import datetime
from typing import Self
from uuid import UUID

from pydantic import Field

from opsswarm.control_plane.schemas import StrictApiModel
from opsswarm.follow_up import (
    ReportActionItem,
    ReportActionItemCompletion,
    ReportActionItemCreation,
    ReportActionItemEvent,
    ReportActionItemEventType,
    ReportActionItemGovernanceEntry,
    ReportActionItemGovernancePage,
    ReportActionItemPage,
    ReportActionItemStatus,
)
from opsswarm.incidents import IncidentSeverity
from opsswarm.reports import IncidentReportCreation, StoredIncidentReport
from opsswarm.reports.models import ReportContent


class CreateIncidentReportRequest(StrictApiModel):
    """生成复盘快照时使用的乐观锁版本和人工身份。"""

    expected_incident_version: int = Field(ge=1)
    actor_id: str | None = Field(default=None, min_length=1, max_length=100)


class IncidentReportResponse(StrictApiModel):
    """不可变事故复盘快照及其内容摘要。"""

    id: UUID
    incident_id: UUID
    incident_version: int
    schema_version: str
    content_hash: str
    content: ReportContent
    created_at: datetime

    @classmethod
    def from_stored(cls, stored: StoredIncidentReport) -> Self:
        return cls.model_validate(stored.model_dump())


class CreateIncidentReportResponse(StrictApiModel):
    """区分首次冻结和幂等读取的报告响应。"""

    created: bool
    report: IncidentReportResponse

    @classmethod
    def from_creation(cls, creation: IncidentReportCreation) -> Self:
        return cls(
            created=creation.created,
            report=IncidentReportResponse.from_stored(creation.report),
        )


class CreateReportActionItemRequest(StrictApiModel):
    """由工程师为冻结报告登记一项可追踪的改进工作。"""

    idempotency_key: str = Field(
        min_length=8,
        max_length=100,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]+$",
    )
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=1000)
    owner_id: str = Field(min_length=1, max_length=100)
    due_at: datetime
    actor_id: str | None = Field(default=None, min_length=1, max_length=100)


class CompleteReportActionItemRequest(StrictApiModel):
    """完成行动项时提交乐观锁版本和不可变审计说明。"""

    expected_version: int = Field(ge=1)
    actor_id: str | None = Field(default=None, min_length=1, max_length=100)
    completion_note: str = Field(min_length=1, max_length=500)


class ReportActionItemResponse(StrictApiModel):
    """报告改进行动项的当前状态。"""

    id: UUID
    report_id: UUID
    idempotency_key: str
    title: str
    description: str
    owner_id: str
    status: ReportActionItemStatus
    version: int
    due_at: datetime
    created_by_id: str
    created_at: datetime
    completed_by_id: str | None
    completion_note: str | None
    completed_at: datetime | None

    @classmethod
    def from_item(cls, item: ReportActionItem) -> Self:
        return cls.model_validate(item.model_dump())


class CreateReportActionItemResponse(StrictApiModel):
    """区分首次创建和相同命令幂等重放。"""

    created: bool
    action_item: ReportActionItemResponse

    @classmethod
    def from_creation(cls, creation: ReportActionItemCreation) -> Self:
        return cls(
            created=creation.created,
            action_item=ReportActionItemResponse.from_item(creation.item),
        )


class CompleteReportActionItemResponse(StrictApiModel):
    """区分首次完成和相同完成命令重试。"""

    completion_applied: bool
    action_item: ReportActionItemResponse

    @classmethod
    def from_completion(cls, completion: ReportActionItemCompletion) -> Self:
        return cls(
            completion_applied=completion.completion_applied,
            action_item=ReportActionItemResponse.from_item(completion.item),
        )


class ReportActionItemPageResponse(StrictApiModel):
    """一个报告下待完成优先的有界行动项列表。"""

    items: tuple[ReportActionItemResponse, ...]
    total: int

    @classmethod
    def from_page(cls, page: ReportActionItemPage) -> Self:
        return cls(
            items=tuple(ReportActionItemResponse.from_item(item) for item in page.items),
            total=page.total,
        )


class ReportActionItemGovernanceIncidentResponse(StrictApiModel):
    """治理列表定位行动项来源所需的最小 Incident 上下文。"""

    id: UUID
    display_number: int
    reference: str
    service_name: str
    title: str
    severity: IncidentSeverity


class ReportActionItemGovernanceEntryResponse(StrictApiModel):
    """跨事故待办中的行动项和来源事故。"""

    action_item: ReportActionItemResponse
    incident: ReportActionItemGovernanceIncidentResponse
    overdue: bool

    @classmethod
    def from_entry(cls, entry: ReportActionItemGovernanceEntry) -> Self:
        return cls(
            action_item=ReportActionItemResponse.from_item(entry.action_item),
            incident=ReportActionItemGovernanceIncidentResponse(
                id=entry.incident_id,
                display_number=entry.incident_display_number,
                reference=f"INC-{entry.incident_display_number:06d}",
                service_name=entry.incident_service_name,
                title=entry.incident_title,
                severity=entry.incident_severity,
            ),
            overdue=entry.overdue,
        )


class ReportActionItemGovernancePageResponse(StrictApiModel):
    """服务器时间判定的跨事故未完成行动项治理页。"""

    items: tuple[ReportActionItemGovernanceEntryResponse, ...]
    total: int
    as_of: datetime
    owner_id: str | None
    overdue_only: bool

    @classmethod
    def from_page(cls, page: ReportActionItemGovernancePage) -> Self:
        return cls(
            items=tuple(
                ReportActionItemGovernanceEntryResponse.from_entry(item) for item in page.items
            ),
            total=page.total,
            as_of=page.as_of,
            owner_id=page.owner_id,
            overdue_only=page.overdue_only,
        )


class ReportActionItemEventResponse(StrictApiModel):
    """一次不可覆盖的行动项状态事件。"""

    cursor: int
    item_id: UUID
    event_type: ReportActionItemEventType
    actor_id: str
    from_status: ReportActionItemStatus | None
    to_status: ReportActionItemStatus
    reason: str
    item_version: int
    occurred_at: datetime

    @classmethod
    def from_event(cls, event: ReportActionItemEvent) -> Self:
        return cls.model_validate(event.model_dump())


class ReportActionItemEventListResponse(StrictApiModel):
    """一个行动项的完整追加式审计时间线。"""

    item_id: UUID
    items: tuple[ReportActionItemEventResponse, ...]
