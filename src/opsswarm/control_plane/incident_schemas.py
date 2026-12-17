"""告警、事故状态与持久时间线的 HTTP 模型。"""

from datetime import datetime
from typing import Self
from uuid import UUID

from pydantic import Field, JsonValue, field_validator

from opsswarm.control_plane.schemas import StrictApiModel
from opsswarm.incidents import (
    ActorType,
    AlertIngestionResult,
    AlertSubmission,
    IncidentEventType,
    IncidentSeverity,
    IncidentStatus,
)
from opsswarm.incidents.persistence import StoredIncident, StoredIncidentEvent
from opsswarm.workroom import (
    WorkroomActionPlanSummary,
    WorkroomApprovalSummary,
    WorkroomEvidenceBoardSummary,
    WorkroomExecutionSummary,
    WorkroomInvestigationSummary,
    WorkroomSnapshot,
    WorkroomVerificationSummary,
)


class AlertRequest(StrictApiModel):
    """外部告警接收请求；接收时间由服务器生成。"""

    source: str = Field(min_length=1, max_length=100)
    external_event_id: str = Field(min_length=1, max_length=200)
    fingerprint: str = Field(min_length=1, max_length=200)
    service_name: str = Field(min_length=1, max_length=100)
    severity: IncidentSeverity
    title: str = Field(min_length=1, max_length=200)
    payload: dict[str, JsonValue] = Field(default_factory=dict)
    occurred_at: datetime

    @field_validator("occurred_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("occurred_at 必须包含时区")
        return value

    def to_submission(self, *, ingested_at: datetime) -> AlertSubmission:
        """转换为不依赖 FastAPI 的告警领域输入。"""

        return AlertSubmission(
            source=self.source,
            external_event_id=self.external_event_id,
            fingerprint=self.fingerprint,
            service_name=self.service_name,
            severity=self.severity,
            title=self.title,
            payload=self.payload,
            occurred_at=self.occurred_at,
            ingested_at=ingested_at,
        )


class CloseIncidentRequest(StrictApiModel):
    """工程师确认关闭事故所需的乐观锁和审计信息。"""

    expected_version: int = Field(ge=1)
    actor_id: str | None = Field(default=None, min_length=1, max_length=100)
    reason: str = Field(min_length=1, max_length=500)


class IncidentResponse(StrictApiModel):
    """Incident 当前快照的 HTTP 表示。"""

    id: UUID
    display_number: int
    reference: str
    service_name: str
    title: str
    severity: IncidentSeverity
    status: IncidentStatus
    fingerprint: str
    version: int
    started_at: datetime
    resolved_at: datetime | None
    closed_at: datetime | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_stored(cls, stored: StoredIncident) -> Self:
        incident = stored.incident
        return cls(
            id=incident.id,
            display_number=stored.display_number,
            reference=f"INC-{stored.display_number:06d}",
            service_name=incident.service_name,
            title=incident.title,
            severity=incident.severity,
            status=incident.status,
            fingerprint=incident.fingerprint,
            version=incident.version,
            started_at=incident.started_at,
            resolved_at=incident.resolved_at,
            closed_at=incident.closed_at,
            created_at=incident.created_at,
            updated_at=incident.updated_at,
        )


class IncidentWorkroomResponse(StrictApiModel):
    """同一数据库快照中的事故调查与处置链路。"""

    incident_id: UUID
    incident_version: int
    investigation: WorkroomInvestigationSummary | None
    evidence_board: WorkroomEvidenceBoardSummary | None
    action_plan: WorkroomActionPlanSummary | None
    approval_request: WorkroomApprovalSummary | None
    operation_execution: WorkroomExecutionSummary | None
    verification_run: WorkroomVerificationSummary | None

    @classmethod
    def from_snapshot(cls, snapshot: WorkroomSnapshot) -> Self:
        return cls.model_validate(snapshot.model_dump())


class AlertIngestionResponse(StrictApiModel):
    """告警接收结果以及幂等判定。"""

    incident: IncidentResponse
    alert_id: UUID
    deduplicated: bool
    created_incident: bool

    @classmethod
    def from_result(cls, result: AlertIngestionResult) -> Self:
        return cls(
            incident=IncidentResponse.from_stored(
                StoredIncident(
                    incident=result.incident,
                    display_number=result.display_number,
                )
            ),
            alert_id=result.alert_id,
            deduplicated=result.deduplicated,
            created_incident=result.created_incident,
        )


class IncidentPageResponse(StrictApiModel):
    """基于展示序号倒序游标的 Incident 页面。"""

    items: list[IncidentResponse]
    next_before_display_number: int | None


class IncidentEventResponse(StrictApiModel):
    """可通过全局游标重放的一条 Incident 事件。"""

    cursor: int
    incident_id: UUID
    event_type: IncidentEventType
    actor_type: ActorType
    actor_id: str | None
    from_status: IncidentStatus | None
    to_status: IncidentStatus
    reason: str
    incident_version: int
    payload: dict[str, JsonValue]
    occurred_at: datetime

    @classmethod
    def from_stored(cls, stored: StoredIncidentEvent) -> Self:
        event = stored.event
        return cls(
            cursor=stored.cursor,
            incident_id=event.incident_id,
            event_type=event.event_type,
            actor_type=event.actor.actor_type,
            actor_id=event.actor.actor_id,
            from_status=event.from_status,
            to_status=event.to_status,
            reason=event.reason,
            incident_version=event.incident_version,
            payload=dict(stored.payload),
            occurred_at=event.occurred_at,
        )


class IncidentEventPageResponse(StrictApiModel):
    """基于全局事件号正序游标的时间线页面。"""

    items: list[IncidentEventResponse]
    next_after_cursor: int | None
