"""历史白名单操作执行的 PostgreSQL 查询。"""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from opsswarm.execution.errors import (
    OperationExecutionNotFound,
)
from opsswarm.execution.models import ExecutionStatus, OperationFailure, OperationResult
from opsswarm.execution.persistence.records import (
    StoredOperationExecution,
)
from opsswarm.execution.persistence.tables import OperationExecutionRow


class OperationExecutionStore:
    """读取已保存的历史操作、结果和租约记录。"""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def get(self, execution_id: UUID) -> StoredOperationExecution:
        async with self._session_factory() as session:
            row = await session.get(OperationExecutionRow, execution_id)
            if row is None:
                raise OperationExecutionNotFound(execution_id)
            return stored_operation_execution_from_row(row)


def stored_operation_execution_from_row(
    row: OperationExecutionRow,
) -> StoredOperationExecution:
    """把数据库执行行转换为不暴露 ORM 状态的稳定读取模型。"""

    return StoredOperationExecution(
        id=row.id,
        idempotency_key=row.idempotency_key,
        incident_id=row.incident_id,
        approval_request_id=row.approval_request_id,
        action_plan_id=row.action_plan_id,
        action_plan_version=row.action_plan_version,
        action_step_id=row.action_step_id,
        status=ExecutionStatus(row.status),
        executor_name=row.executor_name,
        incident_version_before=row.incident_version_before,
        attempt_count=row.attempt_count,
        lease_token=row.lease_token,
        locked_until=row.locked_until,
        result=OperationResult.model_validate(row.result) if row.result is not None else None,
        failure=(
            OperationFailure(error_code=row.error_code, message=row.error_message)
            if row.error_code is not None and row.error_message is not None
            else None
        ),
        created_at=row.created_at,
        updated_at=row.updated_at,
        completed_at=row.completed_at,
    )
