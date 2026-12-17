"""在共享预算内按轮综合已提交材料并保存待审查开放假设。"""

from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from opsswarm.investigation.budget.contracts import CallOperation
from opsswarm.investigation.budget.input_diagnostics import RootInputBudgetExceeded
from opsswarm.investigation.budget.model_caller import BudgetedModelCaller
from opsswarm.investigation.budget.model_contracts import (
    ModelBudgetPolicy,
    ModelInput,
)
from opsswarm.investigation.budget.runtime import BudgetedCallRunner
from opsswarm.investigation.budget.tables import CallReservationRow
from opsswarm.investigation.context.contracts import ContextManifest
from opsswarm.investigation.context.service import TaskContextService
from opsswarm.investigation.dynamic_contracts import (
    FirstRoundInvestigationResult,
    FollowUpExecutionResult,
    ThirdRoundExecutionResult,
)
from opsswarm.investigation.models import InvestigationRequest
from opsswarm.investigation.persistence.tables import InvestigationRunRow
from opsswarm.investigation.synthesis.abstention import (
    SYNTHESIS_OUTCOME_POLICY,
    InsufficientEvidence,
    SynthesisAbstentionResult,
    SynthesisDecision,
    SynthesisNeedsHuman,
)
from opsswarm.investigation.synthesis.contracts import (
    OpenHypothesisProposal,
    OpenHypothesisRecord,
    SynthesisModelResult,
)
from opsswarm.investigation.synthesis.input import build_synthesis_input
from opsswarm.investigation.synthesis.persistence import (
    OpenHypothesisStore,
    validated_synthesis_call,
)
from opsswarm.investigation.tasks.errors import TaskFactConflict
from opsswarm.investigation.tasks.results import SpecialistTaskResult


def utc_now() -> datetime:
    return datetime.now(UTC)


class FollowUpSynthesisInputExceeded(RootInputBudgetExceeded):
    """第二轮补查已完成，综合尚无模型预留。"""

    def __init__(self, error: RootInputBudgetExceeded, execution: FollowUpExecutionResult) -> None:
        super().__init__(
            error.diagnostics, operation=error.operation, round_number=error.round_number
        )
        self.execution = execution


def synthesis_result(
    proposal: OpenHypothesisProposal | SynthesisDecision,
) -> SynthesisModelResult | SynthesisAbstentionResult:
    if isinstance(proposal, SynthesisDecision):
        if proposal.abstention is not None:
            return SynthesisAbstentionResult(abstention=proposal.abstention)
        assert proposal.hypothesis is not None
        proposal = proposal.hypothesis
    return SynthesisModelResult(proposal=proposal)


class _RoundSynthesizer:
    """按显式轮次综合材料，并复用共享预算与开放假设存储。"""

    def __init__(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        run_id: UUID,
        lease_token: UUID,
        model: BaseChatModel,
        policy: ModelBudgetPolicy,
        runner: BudgetedCallRunner,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._factory = factory
        self._run_id = run_id
        self._lease_token = lease_token
        self._model = model
        self._policy = policy
        self._runner = runner
        self._store = OpenHypothesisStore(factory, clock=clock)

    async def _synthesize_first_round(
        self,
        request: InvestigationRequest,
        first_round: FirstRoundInvestigationResult,
    ) -> OpenHypothesisRecord:
        return await self._synthesize_round(
            request,
            round_id=first_round.coordination_plan.round_id,
            round_number=1,
            specialist_results=first_round.specialist_results,
        )

    async def _synthesize_round(
        self,
        request: InvestigationRequest,
        *,
        round_id: UUID,
        round_number: int,
        specialist_results: tuple[SpecialistTaskResult, ...],
    ) -> OpenHypothesisRecord:
        existing = await self._store.get_existing(
            self._run_id, round_id, lease_token=self._lease_token
        )
        if existing is not None:
            return existing
        async with self._factory() as session:
            run = await session.get(InvestigationRunRow, self._run_id)
            if run is None:
                raise TaskFactConflict("dynamic_synthesis_call_invalid", "动态综合运行不存在")
            allow_abstention = run.synthesis_outcome_policy == SYNTHESIS_OUTCOME_POLICY
        if allow_abstention and not any(item.evidence for item in specialist_results):
            raise SynthesisNeedsHuman(round_id, InsufficientEvidence(reason="empty_snapshot"))
        supplied = build_synthesis_input(
            request,
            specialist_results,
            round_number=round_number,
            allow_abstention=allow_abstention,
        )
        packet = await TaskContextService(self._factory, self._run_id).prepare(
            supplied,
            CallOperation.SYNTHESIZE,
            None,
            self._policy,
            round_number - 1,
        )
        if not isinstance(packet.model_input, ModelInput):
            raise TaskFactConflict(
                "dynamic_synthesis_context_invalid", "动态综合上下文返回了错误输入类型"
            )
        called = await self._reusable_call(
            packet.model_input,
            packet.manifest,
            invocation_index=round_number - 1,
        )
        if called is None:
            call_ids: list[UUID] = []
            schema: type[OpenHypothesisProposal | SynthesisDecision] = (
                SynthesisDecision if allow_abstention else OpenHypothesisProposal
            )
            proposal = await BudgetedModelCaller(self._model, self._policy, self._runner).invoke(
                schema,
                [
                    SystemMessage(content=message.content)
                    if message.role == "system"
                    else HumanMessage(content=message.content)
                    for message in supplied.messages
                ],
                CallOperation.SYNTHESIZE,
                prepared_packet=packet,
                result_factory=synthesis_result,
                reservation_observer=call_ids.append,
                invocation_index=round_number - 1,
            )
            if len(call_ids) != 1:
                raise TaskFactConflict(
                    "dynamic_synthesis_call_invalid", "动态综合没有生成唯一预留身份"
                )
            called = call_ids[0], synthesis_result(proposal)
        call_id, result = called
        if isinstance(result, SynthesisAbstentionResult):
            raise SynthesisNeedsHuman(
                round_id,
                InsufficientEvidence(
                    reason="model_abstained", source_call_id=call_id, abstention=result.abstention
                ),
            )
        record, _ = await self._store.save(
            self._run_id,
            round_id,
            lease_token=self._lease_token,
            proposal=result.proposal,
            source_call_id=call_id,
        )
        return record

    async def _get_completed_first_round(
        self, first_round: FirstRoundInvestigationResult
    ) -> OpenHypothesisRecord:
        record = await self._store.get_existing(
            self._run_id,
            first_round.coordination_plan.round_id,
            lease_token=self._lease_token,
        )
        if record is None:
            raise TaskFactConflict("open_hypothesis_missing", "动态首轮尚未保存开放假设")
        return record

    async def _reusable_call(
        self,
        model_input: ModelInput,
        manifest: ContextManifest,
        *,
        invocation_index: int,
    ) -> tuple[UUID, SynthesisModelResult | SynthesisAbstentionResult] | None:
        async with self._factory() as session:
            run = await session.get(InvestigationRunRow, self._run_id)
            if run is None:
                raise TaskFactConflict("dynamic_synthesis_call_invalid", "动态综合运行不存在")
            rows = list(
                await session.scalars(
                    select(CallReservationRow)
                    .where(
                        CallReservationRow.investigation_run_id == self._run_id,
                        CallReservationRow.operation == CallOperation.SYNTHESIZE.value,
                        CallReservationRow.status == "succeeded",
                        CallReservationRow.invocation_index == invocation_index,
                    )
                    .order_by(CallReservationRow.sequence)
                )
            )
            if len(rows) > 1:
                raise TaskFactConflict(
                    "dynamic_synthesis_call_conflict", "当前轮次存在多个成功综合调用"
                )
            for row in rows:
                saved_input, result, saved_manifest = await validated_synthesis_call(
                    session, run, row.id
                )
                if saved_input == model_input and saved_manifest == manifest:
                    return row.id, result
            if rows:
                raise TaskFactConflict(
                    "dynamic_synthesis_call_conflict", "当前轮次已有使用其他材料完成的综合调用"
                )
            return None


class FirstRoundSynthesizer(_RoundSynthesizer):
    """模型只提出首轮开放假设，持久化层注入待审查状态。"""

    async def synthesize(
        self,
        request: InvestigationRequest,
        first_round: FirstRoundInvestigationResult,
    ) -> OpenHypothesisRecord:
        return await self._synthesize_first_round(request, first_round)

    async def get_completed(
        self, first_round: FirstRoundInvestigationResult
    ) -> OpenHypothesisRecord:
        return await self._get_completed_first_round(first_round)


class SecondRoundSynthesizer(_RoundSynthesizer):
    """只投影第二轮补查结果，并保存与第二轮计划绑定的新开放假设。"""

    async def synthesize(
        self,
        request: InvestigationRequest,
        execution: FollowUpExecutionResult,
    ) -> OpenHypothesisRecord:
        plan = execution.follow_up_plan
        if (
            execution.review_route.decision.route != "follow_up"
            or plan is None
            or plan.plan.assignment.round_number != 2
        ):
            raise TaskFactConflict(
                "follow_up_synthesis_scope_invalid", "第二轮综合缺少已完成的补查计划"
            )
        try:
            return await self._synthesize_round(
                request,
                round_id=plan.round_id,
                round_number=2,
                specialist_results=execution.follow_up_results,
            )
        except RootInputBudgetExceeded as error:
            if error.diagnostics.violations == ("model_input_budget_exceeded",):
                raise FollowUpSynthesisInputExceeded(error, execution) from error
            raise

    async def get_completed(self, execution: FollowUpExecutionResult) -> OpenHypothesisRecord:
        plan = execution.follow_up_plan
        if (
            execution.review_route.decision.route != "follow_up"
            or plan is None
            or plan.plan.assignment.round_number != 2
        ):
            raise TaskFactConflict(
                "follow_up_synthesis_scope_invalid", "第二轮综合缺少已完成的补查计划"
            )
        record = await self._store.get_existing(
            self._run_id,
            plan.round_id,
            lease_token=self._lease_token,
        )
        if record is None:
            raise TaskFactConflict("open_hypothesis_missing", "第二轮尚未保存开放假设")
        return record


class ThirdRoundSynthesizer(_RoundSynthesizer):
    """只投影第三轮专业结果，并保存与第三轮计划绑定的新开放假设。"""

    async def synthesize(
        self,
        request: InvestigationRequest,
        execution: ThirdRoundExecutionResult,
    ) -> OpenHypothesisRecord:
        plan = execution.third_round_plan
        if plan is None or plan.plan.assignment.round_number != 3:
            raise TaskFactConflict(
                "third_round_synthesis_scope_invalid", "第三轮综合缺少已完成的第三轮计划"
            )
        return await self._synthesize_round(
            request,
            round_id=plan.round_id,
            round_number=3,
            specialist_results=execution.third_round_results,
        )

    async def get_completed(self, execution: ThirdRoundExecutionResult) -> OpenHypothesisRecord:
        plan = execution.third_round_plan
        if plan is None or plan.plan.assignment.round_number != 3:
            raise TaskFactConflict(
                "third_round_synthesis_scope_invalid", "第三轮综合缺少已完成的第三轮计划"
            )
        record = await self._store.get_existing(
            self._run_id,
            plan.round_id,
            lease_token=self._lease_token,
        )
        if record is None:
            raise TaskFactConflict("open_hypothesis_missing", "第三轮尚未保存开放假设")
        return record
