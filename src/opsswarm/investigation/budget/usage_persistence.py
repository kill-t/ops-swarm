"""在调用结算的同一事务内追加供应商细分。"""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from opsswarm.investigation.budget.model_contracts import ReportedModelUsage
from opsswarm.investigation.budget.reported_usage import CapturedModelUsage
from opsswarm.investigation.budget.tables import ReportedUsageDetailsRow


async def save_reported_usage_details(
    session: AsyncSession, call_id: UUID, usage: ReportedModelUsage | None
) -> None:
    if isinstance(usage, CapturedModelUsage):
        # PostgreSQL 先核对同一事务内已经结算的调用及其原始总量。
        await session.flush()
        session.add(ReportedUsageDetailsRow(call_id=call_id, **usage.details.model_dump()))
