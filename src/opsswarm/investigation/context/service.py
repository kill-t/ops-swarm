"""组织上下文读取和纯组装，事务提交仍由预算仓储负责。"""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from opsswarm.investigation.budget.contracts import CallOperation
from opsswarm.investigation.budget.input_diagnostics import (
    ModelInputBudgetExceeded,
    RootInputBudgetExceeded,
)
from opsswarm.investigation.budget.model_contracts import ModelBudgetPolicy, ModelInput
from opsswarm.investigation.context.contracts import ContextPacket
from opsswarm.investigation.context.dispatch import build_context
from opsswarm.investigation.context.loading import load_sources
from opsswarm.investigation.errors import InvestigationRunNotFound
from opsswarm.investigation.persistence.tables import InvestigationRunRow


class TaskContextService:
    def __init__(self, factory: async_sessionmaker[AsyncSession], run_id: UUID) -> None:
        self._factory = factory
        self._run_id = run_id

    async def prepare(
        self,
        supplied: ModelInput,
        operation: CallOperation,
        task_id: UUID | None,
        policy: ModelBudgetPolicy,
        invocation_index: int = 0,
    ) -> ContextPacket:
        async with self._factory() as session:
            run = await session.get(InvestigationRunRow, self._run_id)
            if run is None:
                raise InvestigationRunNotFound(self._run_id)
            sources = await load_sources(
                session, run, operation, task_id, invocation_index=invocation_index
            )
        try:
            return build_context(supplied, sources, operation, policy)
        except ModelInputBudgetExceeded as error:
            if (
                error.code == "model_input_budget_exceeded"
                and sources.workflow_version == "v3"
                and operation in (CallOperation.SYNTHESIZE, CallOperation.REVIEW)
                and sources.round_number is not None
            ):
                raise RootInputBudgetExceeded(
                    error.diagnostics, operation=operation, round_number=sources.round_number
                ) from error
            raise
