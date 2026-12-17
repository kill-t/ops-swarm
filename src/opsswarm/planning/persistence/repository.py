"""历史处置计划的 PostgreSQL 读取与风险策略复核。"""

from typing import cast
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from opsswarm.investigation.errors import InvestigationRunNotFound
from opsswarm.investigation.persistence.tables import (
    InvestigationRunRow,
)
from opsswarm.planning.errors import ActionPlanNotFound
from opsswarm.planning.models import (
    ActionParameters,
    ActionPlan,
    ActionPlanStatus,
    ActionStep,
    ActionType,
    RestoreDependencyParameters,
    RiskLevel,
    RollbackConfigurationParameters,
    RollbackReleaseParameters,
    TargetType,
    VerificationRule,
)
from opsswarm.planning.persistence.records import (
    StoredActionPlan,
    StoredActionStep,
)
from opsswarm.planning.persistence.tables import ActionPlanRow, ActionStepRow
from opsswarm.planning.policy import validate_action_plan_policy


class ActionPlanStore:
    """读取旧调查保存的处置计划及其步骤。"""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def get_current(self, run_id: UUID) -> StoredActionPlan:
        """读取调查当前最高版本计划。"""

        async with self._session_factory() as session:
            run_row = await session.get(InvestigationRunRow, run_id)
            if run_row is None:
                raise InvestigationRunNotFound(run_id)
            plan_row = await _current_plan_row(session, run_id)
            if plan_row is None:
                raise ActionPlanNotFound(run_id)
            return await load_action_plan_in_session(session, plan_row)


async def _current_plan_row(session: AsyncSession, run_id: UUID) -> ActionPlanRow | None:
    return cast(
        ActionPlanRow | None,
        await session.scalar(
            select(ActionPlanRow)
            .where(ActionPlanRow.investigation_run_id == run_id)
            .order_by(ActionPlanRow.version.desc())
            .limit(1)
        ),
    )


async def load_action_plan_in_session(
    session: AsyncSession,
    row: ActionPlanRow,
) -> StoredActionPlan:
    """在调用方事务中加载并重验一个完整计划版本。"""
    step_rows = list(
        await session.scalars(
            select(ActionStepRow)
            .where(ActionStepRow.action_plan_id == row.id)
            .order_by(ActionStepRow.step_order)
        )
    )
    plan = ActionPlan(
        version=row.version,
        status=ActionPlanStatus(row.status),
        summary=row.summary,
        risk_level=RiskLevel(row.risk_level),
        requires_human_approval=row.requires_human_approval,
        risk_policy_version=row.risk_policy_version,
        steps=tuple(_action_step(row) for row in step_rows),
    )
    validate_action_plan_policy(plan)
    return StoredActionPlan(
        id=row.id,
        investigation_run_id=row.investigation_run_id,
        hypothesis_id=row.hypothesis_id,
        version=plan.version,
        status=plan.status,
        summary=plan.summary,
        risk_level=plan.risk_level,
        requires_human_approval=plan.requires_human_approval,
        risk_policy_version=plan.risk_policy_version,
        steps=tuple(
            StoredActionStep(
                id=step_row.id,
                **step.model_dump(),
                created_at=step_row.created_at,
            )
            for step_row, step in zip(step_rows, plan.steps, strict=True)
        ),
        created_at=row.created_at,
    )


def _action_step(row: ActionStepRow) -> ActionStep:
    action_type = ActionType(row.action_type)
    return ActionStep(
        step_order=row.step_order,
        action_type=action_type,
        target_type=TargetType(row.target_type),
        target_name=row.target_name,
        parameters=_action_parameters(action_type, row.parameters),
        risk_level=RiskLevel(row.risk_level),
        requires_human_approval=row.requires_human_approval,
        risk_rule_code=row.risk_rule_code,
        risk_rationale=row.risk_rationale,
        verification=VerificationRule.model_validate(row.verification),
    )


def _action_parameters(
    action_type: ActionType,
    parameters: dict[str, object],
) -> ActionParameters:
    if action_type is ActionType.ROLLBACK_RELEASE:
        return RollbackReleaseParameters.model_validate(parameters)
    if action_type is ActionType.ROLLBACK_CONFIGURATION:
        return RollbackConfigurationParameters.model_validate(parameters)
    if action_type is ActionType.RESTORE_DEPENDENCY:
        return RestoreDependencyParameters.model_validate(parameters)
    raise ValueError(f"未知处置动作参数：{action_type.value}")
