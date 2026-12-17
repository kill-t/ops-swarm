"""历史恢复验证运行、不可变样本和调度记录的 PostgreSQL 查询。"""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from opsswarm.planning import (
    VerificationOperator,
    VerificationRule,
)
from opsswarm.verification.errors import (
    VerificationRunNotFound,
    VerificationWorkItemNotFound,
)
from opsswarm.verification.models import (
    VerificationFailure,
    VerificationSampleStatus,
    VerificationStatus,
    VerificationWorkItemError,
    VerificationWorkItemStatus,
)
from opsswarm.verification.persistence.records import (
    StoredVerificationRun,
    StoredVerificationSample,
    StoredVerificationWorkItem,
)
from opsswarm.verification.persistence.tables import (
    VerificationRunRow,
    VerificationSampleRow,
    VerificationWorkItemRow,
)


class VerificationStore:
    """读取历史恢复结论、逐次采样和调度记录。"""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def get(self, run_id: UUID) -> StoredVerificationRun:
        async with self._session_factory() as session:
            row = await session.get(VerificationRunRow, run_id)
            if row is None:
                raise VerificationRunNotFound(run_id)
            return await _load_stored_run(session, row)

    async def get_work_item(self, run_id: UUID) -> StoredVerificationWorkItem:
        """读取验证运行唯一的调度任务，不暴露为可修改对象。"""

        async with self._session_factory() as session:
            row = await session.scalar(
                select(VerificationWorkItemRow).where(
                    VerificationWorkItemRow.verification_run_id == run_id
                )
            )
            if row is None:
                raise VerificationWorkItemNotFound(run_id)
            return _stored_work_item(row)


async def _load_stored_run(
    session: AsyncSession,
    row: VerificationRunRow,
) -> StoredVerificationRun:
    sample_rows = tuple(
        (
            await session.scalars(
                select(VerificationSampleRow)
                .where(VerificationSampleRow.verification_run_id == row.id)
                .order_by(VerificationSampleRow.sequence)
            )
        ).all()
    )
    samples = tuple(_stored_sample(item) for item in sample_rows)
    return StoredVerificationRun(
        id=row.id,
        operation_execution_id=row.operation_execution_id,
        incident_id=row.incident_id,
        action_step_id=row.action_step_id,
        status=VerificationStatus(row.status),
        verifier_name=row.verifier_name,
        incident_version_before=row.incident_version_before,
        rule=_rule_from_row(row),
        successful_sample_count=row.successful_sample_count,
        first_success_at=row.first_success_at,
        last_observed_at=row.last_observed_at,
        failure=(
            VerificationFailure(error_code=row.failure_code, message=row.failure_message)
            if row.failure_code is not None and row.failure_message is not None
            else None
        ),
        created_at=row.created_at,
        updated_at=row.updated_at,
        completed_at=row.completed_at,
        samples=samples,
    )


def _stored_sample(row: VerificationSampleRow) -> StoredVerificationSample:
    return StoredVerificationSample(
        id=row.id,
        verification_run_id=row.verification_run_id,
        idempotency_key=row.idempotency_key,
        sequence=row.sequence,
        status=VerificationSampleStatus(row.status),
        signal=row.signal,
        observed_value=row.observed_value,
        threshold=row.threshold,
        http_status=row.http_status,
        failure=(
            VerificationFailure(
                error_code=row.error_code,
                message=row.error_message,
                http_status=row.http_status,
            )
            if row.error_code is not None and row.error_message is not None
            else None
        ),
        observed_at=row.observed_at,
    )


def _stored_work_item(row: VerificationWorkItemRow) -> StoredVerificationWorkItem:
    return StoredVerificationWorkItem(
        id=row.id,
        verification_run_id=row.verification_run_id,
        status=VerificationWorkItemStatus(row.status),
        next_sample_sequence=row.next_sample_sequence,
        available_at=row.available_at,
        locked_by=row.locked_by,
        locked_until=row.locked_until,
        lease_token=row.lease_token,
        attempt_count=row.attempt_count,
        consecutive_failure_count=row.consecutive_failure_count,
        last_error=(
            VerificationWorkItemError(
                error_code=row.last_error_code,
                message=row.last_error_message,
            )
            if row.last_error_code is not None and row.last_error_message is not None
            else None
        ),
        created_at=row.created_at,
        updated_at=row.updated_at,
        completed_at=row.completed_at,
    )


def _rule_from_row(row: VerificationRunRow) -> VerificationRule:
    return VerificationRule(
        signal=row.signal,
        operator=VerificationOperator(row.operator),
        threshold=row.threshold,
        observation_window_seconds=row.observation_window_seconds,
        required_successful_samples=row.required_successful_samples,
    )
