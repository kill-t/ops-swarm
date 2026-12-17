"""历史审批请求的 PostgreSQL 查询与计划摘要复核。"""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from opsswarm.approval.errors import (
    ApprovalPlanIntegrityViolation,
    ApprovalRequestNotFound,
)
from opsswarm.approval.models import (
    ApprovalRequestStatus,
)
from opsswarm.approval.persistence.records import (
    StoredApprovalRequest,
)
from opsswarm.approval.persistence.tables import ApprovalRequestRow
from opsswarm.incidents import (
    ActorType,
)
from opsswarm.investigation.persistence.tables import InvestigationRunRow
from opsswarm.planning import action_plan_content_hash
from opsswarm.planning.persistence import load_action_plan_in_session
from opsswarm.planning.persistence.records import StoredActionPlan
from opsswarm.planning.persistence.tables import ActionPlanRow


class ApprovalRequestStore:
    """读取旧审批及其决定审计。"""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def get(self, request_id: UUID) -> StoredApprovalRequest:
        """读取请求并重算计划摘要，阻止审批对象静默变化。"""

        async with self._session_factory() as session:
            row = await session.get(ApprovalRequestRow, request_id)
            if row is None:
                raise ApprovalRequestNotFound(request_id)
            return await load_approval_request_in_session(session, row)


async def load_approval_request_in_session(
    session: AsyncSession,
    row: ApprovalRequestRow,
) -> StoredApprovalRequest:
    """在调用方事务中读取并重验审批绑定的计划内容。"""
    plan_row = await session.get(ActionPlanRow, row.action_plan_id)
    if plan_row is None:
        raise RuntimeError("审批请求关联的处置计划不存在")
    run_row = await session.get(InvestigationRunRow, plan_row.investigation_run_id)
    if run_row is None:
        raise RuntimeError("审批请求关联的调查运行不存在")
    stored_plan = await load_action_plan_in_session(session, plan_row)
    return stored_approval_request_from_plan(
        row,
        stored_plan=stored_plan,
        incident_id=run_row.incident_id,
    )


def stored_approval_request_from_plan(
    row: ApprovalRequestRow,
    *,
    stored_plan: StoredActionPlan,
    incident_id: UUID,
) -> StoredApprovalRequest:
    """使用已加载计划构造请求，并重验审批时冻结的内容摘要。"""

    if _content_hash(stored_plan) != row.plan_content_hash:
        raise ApprovalPlanIntegrityViolation(row.id)
    return StoredApprovalRequest(
        id=row.id,
        incident_id=incident_id,
        action_plan_id=row.action_plan_id,
        action_plan_version=row.action_plan_version,
        plan_content_hash=row.plan_content_hash,
        status=ApprovalRequestStatus(row.status),
        requested_by_type=ActorType(row.requested_by_type),
        requested_by_id=row.requested_by_id,
        request_reason=row.request_reason,
        expires_at=row.expires_at,
        created_at=row.created_at,
        decided_by_type=(
            ActorType(row.decided_by_type) if row.decided_by_type is not None else None
        ),
        decided_by_id=row.decided_by_id,
        decision_reason=row.decision_reason,
        decided_at=row.decided_at,
    )


def _content_hash(plan: StoredActionPlan) -> str:
    return action_plan_content_hash(
        plan.to_domain(),
        plan_id=plan.id,
        investigation_run_id=plan.investigation_run_id,
        hypothesis_id=plan.hypothesis_id,
    )
