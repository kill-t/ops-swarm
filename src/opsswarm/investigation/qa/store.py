"""事故问答的原子准入、领取和结果提交。"""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from opsswarm.investigation.budget.model_contracts import ReportedModelUsage
from opsswarm.investigation.persistence.tables import InvestigationRunRow
from opsswarm.investigation.qa.contracts import (
    LEASE_SECONDS,
    MAX_DAILY_TURNS,
    MAX_TURNS,
    QUEUE_SECONDS,
    Answer,
    AskQuestion,
    Turn,
)
from opsswarm.investigation.qa.tables import QuestionRow


class QuestionError(Exception):
    def __init__(self, code: str, message: str, status: int) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def _expired(now: datetime):
    return or_(QuestionRow.deadline <= now, QuestionRow.lease_until <= now)


def _public(row: QuestionRow, now: datetime) -> Turn:
    turn = Turn.model_validate(row, from_attributes=True)
    if row.status in ("queued", "running") and (
        now >= row.deadline or (row.lease_until is not None and now >= row.lease_until)
    ):
        return turn.model_copy(update={"status": "failed", "error_code": "expired"})
    return turn


class QuestionStore:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self.sessions = sessions

    async def _verify_run(self, session: AsyncSession, incident_id: UUID, run_id: UUID) -> None:
        valid = await session.scalar(
            select(InvestigationRunRow.id).where(
                InvestigationRunRow.id == run_id,
                InvestigationRunRow.incident_id == incident_id,
                InvestigationRunRow.data_source_mode == "live",
                InvestigationRunRow.workflow_version == "v3",
            )
        )
        if valid is None:
            raise QuestionError("question_run_not_found", "当前事故下没有该现场调查。", 404)

    @staticmethod
    def _owner(run_id: UUID, subject_id: str):
        return and_(QuestionRow.run_id == run_id, QuestionRow.subject_id == subject_id)

    async def list_turns(self, incident_id: UUID, run_id: UUID, subject_id: str) -> list[Turn]:
        async with self.sessions() as session:
            await self._verify_run(session, incident_id, run_id)
            now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            rows = await session.scalars(
                select(QuestionRow)
                .where(
                    self._owner(run_id, subject_id),
                )
                .order_by(QuestionRow.created_at, QuestionRow.id)
            )
            return [_public(row, now) for row in rows]

    async def admit(
        self,
        incident_id: UUID,
        run_id: UUID,
        subject_id: str,
        expires_at: datetime,
        ask: AskQuestion,
    ) -> Turn:
        async with self.sessions() as session, session.begin():
            await self._verify_run(session, incident_id, run_id)
            # 所有部署内提交共用锁，保证跨会话并发时日限额也不会多发。
            await session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended('incident-questions-v1', 0))")
            )
            now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            if expires_at <= now:
                raise QuestionError("operator_unauthenticated", "操作者凭据已过期。", 401)
            rows = list(
                await session.scalars(select(QuestionRow).where(self._owner(run_id, subject_id)))
            )
            for row in rows:
                if row.request_id == ask.request_id:
                    if row.question != ask.question:
                        raise QuestionError(
                            "question_request_conflict", "该请求标识已绑定另一条问题。", 409
                        )
                    return _public(row, now)
            if any(_public(row, now).status in ("queued", "running") for row in rows):
                raise QuestionError("question_in_progress", "当前会话已有问题正在处理。", 409)
            day_start = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
            count = await session.scalar(
                select(func.count())
                .select_from(QuestionRow)
                .where(
                    QuestionRow.created_at >= day_start,
                )
            )
            if len(rows) >= MAX_TURNS or (count is not None and count >= MAX_DAILY_TURNS):
                raise QuestionError("question_budget_exceeded", "已达到问答使用上限。", 429)
            row = QuestionRow(
                id=uuid4(),
                run_id=run_id,
                subject_id=subject_id,
                request_id=ask.request_id,
                question=ask.question,
                status="queued",
                created_at=now,
                credential_expires_at=expires_at,
                deadline=min(expires_at, now + timedelta(seconds=QUEUE_SECONDS)),
            )
            session.add(row)
            return _public(row, now)

    async def claim(self) -> QuestionRow | None:
        async with self.sessions() as session, session.begin():
            now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            candidates = await session.scalars(
                select(QuestionRow)
                .where(
                    QuestionRow.status.in_(("queued", "running")),
                    or_(_expired(now), QuestionRow.status == "queued"),
                )
                .order_by(QuestionRow.created_at, QuestionRow.id)
                .with_for_update(skip_locked=True)
                .limit(8)
            )
            for row in candidates:
                if _public(row, now).status == "failed":
                    row.status = "failed"
                    row.error_code = "expired"
                    row.lease_until = None
                    continue
                row.status = "running"
                row.lease_until = min(row.deadline, now + timedelta(seconds=LEASE_SECONDS))
                return row
            return None

    async def lease_active(self, row: QuestionRow) -> bool:
        async with self.sessions() as session:
            return bool(
                await session.scalar(
                    select(QuestionRow.id).where(
                        QuestionRow.id == row.id,
                        QuestionRow.status == "running",
                        QuestionRow.lease_until == row.lease_until,
                        QuestionRow.lease_until > func.clock_timestamp(),
                    )
                )
            )

    async def history(self, row: QuestionRow) -> list[QuestionRow]:
        async with self.sessions() as session:
            return list(
                await session.scalars(
                    select(QuestionRow)
                    .where(
                        self._owner(row.run_id, row.subject_id),
                        QuestionRow.status == "answered",
                        QuestionRow.created_at < row.created_at,
                    )
                    .order_by(QuestionRow.created_at.desc())
                    .limit(3)
                )
            )

    async def complete(
        self,
        row: QuestionRow,
        *,
        answer: Answer | None = None,
        error_code: str | None = None,
        usage: ReportedModelUsage | None = None,
    ) -> None:
        async with self.sessions() as session, session.begin():
            await session.execute(
                update(QuestionRow)
                .where(
                    QuestionRow.id == row.id,
                    QuestionRow.status == "running",
                    QuestionRow.lease_until == row.lease_until,
                    QuestionRow.lease_until > func.clock_timestamp(),
                    QuestionRow.credential_expires_at > func.clock_timestamp(),
                )
                .values(
                    status="answered" if answer else "failed",
                    lease_until=None,
                    answer=answer.model_dump(mode="json") if answer else None,
                    error_code=error_code,
                    usage=usage.model_dump(mode="json") if usage else None,
                )
            )
