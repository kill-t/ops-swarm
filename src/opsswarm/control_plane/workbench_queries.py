"""从同一数据库快照聚合周期统计与有界的事故来源索引。"""

from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from opsswarm.experience.lifecycle_tables import ExperienceDisablementRow
from opsswarm.experience.replacement_tables import ExperienceReplacementRow
from opsswarm.experience.review_tables import ExperienceEntryRow
from opsswarm.experience.tables import ExperienceCandidateRow, ExperienceJobRow
from opsswarm.identity.models import OperatorPermission, OperatorPrincipal
from opsswarm.incidents.models import IncidentEventType, IncidentSeverity, IncidentStatus
from opsswarm.incidents.persistence.tables import IncidentEventRow, IncidentRow
from opsswarm.reports.persistence.tables import IncidentReportRow

PAGE_SIZE = 8


class IncidentLink(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: UUID
    display_number: int
    title: str
    service_name: str
    severity: IncidentSeverity


class PeriodCounts(BaseModel):
    incidents_created: int
    recovery_events: int
    closure_events: int
    reports_frozen: int


class ReportLink(BaseModel):
    incident: IncidentLink
    report_id: UUID
    frozen_at: datetime


class ExperienceLink(BaseModel):
    incident: IncidentLink
    entry_id: UUID
    version: int
    confirmed_at: datetime
    status: Literal["active", "disabled", "replaced"]


class Workbench(BaseModel):
    start: datetime
    as_of: datetime
    counts: PeriodCounts
    candidates: list[IncidentLink]
    next_before: int | None
    reports: list[ReportLink]
    experiences: list[ExperienceLink]


async def _period(
    session: AsyncSession,
    start: datetime,
    end: datetime,
) -> PeriodCounts:
    created = await session.scalar(
        select(func.count(IncidentRow.id)).where(
            IncidentRow.created_at >= start,
            IncidentRow.created_at < end,
        )
    )
    recovered, closed = (
        await session.execute(
            select(
                func.count().filter(IncidentEventRow.to_status == IncidentStatus.RESOLVED),
                func.count().filter(IncidentEventRow.to_status == IncidentStatus.CLOSED),
            ).where(
                IncidentEventRow.event_type == IncidentEventType.STATUS_CHANGED,
                IncidentEventRow.occurred_at >= start,
                IncidentEventRow.occurred_at < end,
            )
        )
    ).one()
    reports = await session.scalar(
        select(func.count(IncidentReportRow.id)).where(
            IncidentReportRow.created_at >= start,
            IncidentReportRow.created_at < end,
        )
    )
    return PeriodCounts(
        incidents_created=created or 0,
        recovery_events=recovered,
        closure_events=closed,
        reports_frozen=reports or 0,
    )


async def _candidates(
    session: AsyncSession,
    principal: OperatorPrincipal,
    before: int | None,
) -> list[IncidentRow]:
    permits = principal.permissions
    permissions = {
        OperatorPermission.MANAGE_INCIDENT,
        OperatorPermission.VERIFY_ACTION,
        OperatorPermission.DECIDE_APPROVAL,
        OperatorPermission.EXECUTE_ACTION,
        OperatorPermission.PLAN_ACTION,
        OperatorPermission.REQUEST_APPROVAL,
    }
    if permissions.isdisjoint(permits):
        return []
    query = select(IncidentRow).where(IncidentRow.status != IncidentStatus.CLOSED)
    if OperatorPermission.MANAGE_INCIDENT not in permits:
        query = query.where(
            IncidentRow.status.not_in((IncidentStatus.OPEN, IncidentStatus.RESOLVED))
        )
    if before is not None:
        query = query.where(IncidentRow.display_number < before)
    return list(
        await session.scalars(
            query.order_by(IncidentRow.display_number.desc()).limit(PAGE_SIZE + 1)
        )
    )


async def _reports(session: AsyncSession, start: datetime, end: datetime) -> list[ReportLink]:
    rows = await session.execute(
        select(IncidentRow, IncidentReportRow.id, IncidentReportRow.created_at)
        .join(IncidentReportRow, IncidentReportRow.incident_id == IncidentRow.id)
        .where(IncidentReportRow.created_at >= start, IncidentReportRow.created_at < end)
        .order_by(IncidentReportRow.created_at.desc(), IncidentReportRow.id)
        .limit(PAGE_SIZE)
    )
    return [
        ReportLink(
            incident=IncidentLink.model_validate(incident), report_id=report_id, frozen_at=created
        )
        for incident, report_id, created in rows
    ]


async def _experiences(
    session: AsyncSession, start: datetime, end: datetime
) -> list[ExperienceLink]:
    rows = await session.execute(
        select(
            IncidentRow,
            ExperienceEntryRow.id,
            ExperienceEntryRow.version,
            ExperienceEntryRow.created_at,
            ExperienceDisablementRow.entry_id.label("disabled"),
            ExperienceReplacementRow.entry_id.label("replaced"),
        )
        .select_from(ExperienceEntryRow)
        .join(ExperienceCandidateRow, ExperienceEntryRow.candidate_id == ExperienceCandidateRow.id)
        .join(ExperienceJobRow, ExperienceCandidateRow.job_id == ExperienceJobRow.id)
        .join(IncidentReportRow, ExperienceJobRow.report_id == IncidentReportRow.id)
        .join(IncidentRow, IncidentReportRow.incident_id == IncidentRow.id)
        .outerjoin(
            ExperienceDisablementRow, ExperienceDisablementRow.entry_id == ExperienceEntryRow.id
        )
        .outerjoin(
            ExperienceReplacementRow, ExperienceReplacementRow.entry_id == ExperienceEntryRow.id
        )
        .where(ExperienceEntryRow.created_at >= start, ExperienceEntryRow.created_at < end)
        .order_by(ExperienceEntryRow.created_at.desc(), ExperienceEntryRow.id)
        .limit(PAGE_SIZE)
    )
    return [
        ExperienceLink(
            incident=IncidentLink.model_validate(incident),
            entry_id=entry_id,
            version=version,
            confirmed_at=created,
            status="replaced" if replaced else "disabled" if disabled else "active",
        )
        for incident, entry_id, version, created, disabled, replaced in rows
    ]


async def read_workbench(
    sessions: async_sessionmaker[AsyncSession],
    principal: OperatorPrincipal,
    *,
    days: int,
    before: int | None,
) -> Workbench:
    async with sessions() as session, session.begin():
        await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
        as_of = (await session.execute(select(func.transaction_timestamp()))).scalar_one()
        as_of = as_of.astimezone(UTC)
        start = as_of - timedelta(days=days)
        counts = await _period(session, start, as_of)
        rows = await _candidates(session, principal, before)
        return Workbench(
            start=start,
            as_of=as_of,
            counts=counts,
            candidates=[IncidentLink.model_validate(row) for row in rows[:PAGE_SIZE]],
            next_before=rows[PAGE_SIZE - 1].display_number if len(rows) > PAGE_SIZE else None,
            reports=await _reports(session, start, as_of),
            experiences=await _experiences(session, start, as_of),
        )
