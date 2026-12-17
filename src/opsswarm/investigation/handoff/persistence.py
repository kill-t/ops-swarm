"""在有效父租约下原子交接；查询和重复提交重新核对业务来源。"""

from collections.abc import Callable
from datetime import datetime
from typing import Literal
from uuid import UUID, uuid5

from sqlalchemy import String, and_, exists, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from opsswarm.incidents.persistence.tables import IncidentRow
from opsswarm.investigation.attempts import InvestigationAttemptStatus, ModelUsageTelemetry
from opsswarm.investigation.budget.tables import CallReservationRow
from opsswarm.investigation.errors import (
    InvestigationRunNotFound,
    WorkItemLeaseLost,
    WorkItemNotFound,
)
from opsswarm.investigation.handoff.contracts import (
    BUDGET_HANDOFF_VERSION,
    INSUFFICIENT_EVIDENCE_HANDOFF,
    SYNTHESIS_INPUT_HANDOFF_VERSION,
    SynthesisInputRejection,
    TerminalHandoffRecord,
)
from opsswarm.investigation.handoff.insufficient import validate_insufficient_source
from opsswarm.investigation.handoff.review_budget import (
    validate_review_budget_source,
    validate_synthesis_input_source,
)
from opsswarm.investigation.handoff.tables import InvestigationTerminalHandoffRow
from opsswarm.investigation.persistence.attempt_settlement import finalize_attempt
from opsswarm.investigation.persistence.lease import normalized_now, require_lease
from opsswarm.investigation.persistence.tables import (
    InvestigationAttemptRow,
    InvestigationRunRow,
    WorkItemRow,
)
from opsswarm.investigation.review_routing.contracts import ReviewRoutingRecord
from opsswarm.investigation.review_routing.persistence import validated_review_routing
from opsswarm.investigation.review_routing.tables import InvestigationHypothesisReviewRouteRow
from opsswarm.investigation.synthesis.abstention import InsufficientEvidence
from opsswarm.investigation.tasks.errors import TaskFactConflict
from opsswarm.investigation.tasks.events import append_task_event
from opsswarm.investigation.tasks.tables import AgentTaskRow, InvestigationRoundRow
from opsswarm.investigation.workflow_versions import (
    DynamicStage,
    is_supported_dynamic_source,
    supports_stage,
)


def waiting_status(destination: str) -> str:
    return "await_human" if destination == "await_human" else "await_candidate"


async def terminal_source(
    session: AsyncSession,
    run: InvestigationRunRow,
    route_id: UUID,
    source_sha256: str,
    *,
    unreviewed_round_id: UUID | None = None,
    unreviewed_hypothesis_id: UUID | None = None,
    synthesis_input_rejection: SynthesisInputRejection | None = None,
    handoff_at: datetime | None = None,
) -> ReviewRoutingRecord:
    """终端必须覆盖最高实际轮次，不能把中间补查或未完成工作交出。"""

    row = await session.get(InvestigationHypothesisReviewRouteRow, route_id)
    if (
        run.workflow_version != "v3"
        or not supports_stage(run.graph_version, DynamicStage.THIRD_ROUND_ROUTING)
        or not is_supported_dynamic_source(
            run.graph_version, run.data_source_mode, run.evidence_policy_version
        )
        or row is None
        or row.investigation_run_id != run.id
        or row.content_sha256 != source_sha256
    ):
        raise TaskFactConflict("handoff_source_invalid", "交接缺少同运行、同版本的终端路由")
    route = await validated_review_routing(session, row)
    rounds = list(
        await session.scalars(
            select(InvestigationRoundRow)
            .where(InvestigationRoundRow.investigation_run_id == run.id)
            .order_by(InvestigationRoundRow.round_number)
        )
    )
    unfinished = await session.scalar(
        select(AgentTaskRow.id)
        .where(AgentTaskRow.investigation_run_id == run.id, AgentTaskRow.status != "succeeded")
        .limit(1)
    )
    # 已交接后允许真实新阶段请求在途；其归属仍由完整业务链接约束。
    from opsswarm.investigation.human_prepare.tables import HumanPreparationJobRow
    from opsswarm.investigation.human_review.tables import HumanReviewAttemptRow, HumanReviewJobRow

    human_owner = exists(
        select(HumanReviewAttemptRow.id)
        .join(HumanReviewJobRow, HumanReviewJobRow.id == HumanReviewAttemptRow.job_id)
        .join(
            HumanPreparationJobRow,
            HumanPreparationJobRow.id == HumanReviewJobRow.preparation_job_id,
        )
        .join(
            InvestigationTerminalHandoffRow,
            InvestigationTerminalHandoffRow.id == HumanPreparationJobRow.handoff_id,
        )
        .where(
            HumanReviewAttemptRow.id == CallReservationRow.human_review_attempt_id,
            HumanReviewAttemptRow.investigation_run_id == run.id,
            HumanReviewJobRow.investigation_run_id == run.id,
            HumanPreparationJobRow.investigation_run_id == run.id,
            InvestigationTerminalHandoffRow.investigation_run_id == run.id,
            InvestigationTerminalHandoffRow.investigation_attempt_id
            == CallReservationRow.investigation_attempt_id,
            HumanReviewJobRow.policy_version == "human-input-reassessment-v1",
        )
    )
    from opsswarm.investigation.candidate.tables import CandidateAttemptRow, CandidateJobRow

    candidate_owner = exists(
        select(CandidateAttemptRow.id)
        .join(CandidateJobRow, CandidateJobRow.id == CandidateAttemptRow.job_id)
        .join(
            InvestigationTerminalHandoffRow,
            InvestigationTerminalHandoffRow.investigation_run_id
            == CandidateJobRow.investigation_run_id,
        )
        .where(
            CandidateAttemptRow.id == CallReservationRow.candidate_attempt_id,
            CandidateAttemptRow.investigation_run_id == run.id,
            CandidateJobRow.investigation_run_id == run.id,
            CandidateJobRow.policy_version == "candidate-evaluation-v1",
            CandidateJobRow.source["handoff"]["id"].astext
            == InvestigationTerminalHandoffRow.id.cast(String),
            InvestigationTerminalHandoffRow.investigation_attempt_id
            == CallReservationRow.investigation_attempt_id,
        )
    )
    from opsswarm.incidents.convergence.tables import CandidateIncidentConvergenceRow
    from opsswarm.investigation.reinvestigation.tables import CandidateReinvestigationRow
    from opsswarm.investigation.reinvestigation_coordination.tables import (
        ReflowAttemptRow,
        ReflowJobRow,
    )
    from opsswarm.investigation.settlement.tables import CandidateSettlementRow

    reflow_owner = exists(
        select(ReflowAttemptRow.id)
        .join(ReflowJobRow, ReflowJobRow.id == ReflowAttemptRow.job_id)
        .join(
            CandidateReinvestigationRow,
            CandidateReinvestigationRow.investigation_run_id == ReflowJobRow.investigation_run_id,
        )
        .join(
            CandidateIncidentConvergenceRow,
            CandidateIncidentConvergenceRow.investigation_run_id
            == CandidateReinvestigationRow.investigation_run_id,
        )
        .join(
            CandidateSettlementRow,
            CandidateSettlementRow.investigation_run_id
            == CandidateIncidentConvergenceRow.investigation_run_id,
        )
        .join(
            InvestigationTerminalHandoffRow,
            InvestigationTerminalHandoffRow.id == CandidateSettlementRow.handoff_id,
        )
        .where(
            ReflowAttemptRow.id == CallReservationRow.reinvestigation_attempt_id,
            ReflowAttemptRow.investigation_run_id == run.id,
            ReflowJobRow.investigation_run_id == run.id,
            ReflowJobRow.policy_version == "reinvestigation-coordination-v1",
            ReflowJobRow.source["admission_sha256"].astext
            == CandidateReinvestigationRow.content_sha256,
            ReflowJobRow.source["parent_attempt_id"].astext
            == CallReservationRow.investigation_attempt_id.cast(String),
            InvestigationTerminalHandoffRow.investigation_run_id == run.id,
            InvestigationTerminalHandoffRow.investigation_attempt_id
            == CallReservationRow.investigation_attempt_id,
        )
    )
    from opsswarm.investigation.reinvestigation_dispatch.tables import (
        ReflowDispatchRow,
        ReflowDispatchTaskRow,
    )
    from opsswarm.investigation.reinvestigation_execution.tables import (
        ExecutionAttemptRow,
        ExecutionWorkRow,
    )

    execution_owner = exists(
        select(ExecutionAttemptRow.id)
        .join(ExecutionWorkRow, ExecutionWorkRow.task_id == ExecutionAttemptRow.task_id)
        .join(ReflowDispatchTaskRow, ReflowDispatchTaskRow.id == ExecutionWorkRow.task_id)
        .join(
            ReflowDispatchRow,
            ReflowDispatchRow.investigation_run_id == ExecutionWorkRow.investigation_run_id,
        )
        .join(
            ReflowJobRow, ReflowJobRow.investigation_run_id == ExecutionWorkRow.investigation_run_id
        )
        .where(
            ExecutionAttemptRow.id == CallReservationRow.reflow_task_attempt_id,
            ExecutionAttemptRow.investigation_run_id == run.id,
            ExecutionWorkRow.investigation_run_id == run.id,
            ReflowDispatchTaskRow.investigation_run_id == run.id,
            ReflowDispatchRow.status == "queued",
            ExecutionWorkRow.policy_version == "reinvestigation-task-v1",
            CallReservationRow.reflow_task_id == ExecutionWorkRow.task_id,
            ExecutionWorkRow.dispatch_sha256 == ReflowDispatchRow.content_sha256,
            ExecutionWorkRow.assignment_sha256 == ReflowDispatchTaskRow.assignment_sha256,
            ReflowJobRow.source["parent_attempt_id"].astext
            == CallReservationRow.investigation_attempt_id.cast(String),
        )
    )
    from opsswarm.investigation.reinvestigation_synthesis.tables import (
        SynthesisAttemptRow,
        SynthesisJobRow,
    )

    synthesis_owner = exists(
        select(SynthesisAttemptRow.id)
        .join(SynthesisJobRow, SynthesisJobRow.id == SynthesisAttemptRow.job_id)
        .join(ReflowJobRow, ReflowJobRow.id == SynthesisJobRow.id)
        .where(
            SynthesisAttemptRow.id == CallReservationRow.reflow_synthesis_attempt_id,
            SynthesisAttemptRow.investigation_run_id == run.id,
            SynthesisJobRow.investigation_run_id == run.id,
            SynthesisJobRow.policy_version == "reinvestigation-synthesis-v1",
            ReflowJobRow.source["parent_attempt_id"].astext
            == CallReservationRow.investigation_attempt_id.cast(String),
        )
    )
    from opsswarm.investigation.reinvestigation_review.tables import (
        ReflowReviewAttemptRow,
        ReflowReviewJobRow,
    )

    review_owner = exists(
        select(ReflowReviewAttemptRow.id)
        .join(ReflowReviewJobRow, ReflowReviewJobRow.id == ReflowReviewAttemptRow.job_id)
        .join(SynthesisJobRow, SynthesisJobRow.id == ReflowReviewJobRow.id)
        .where(
            ReflowReviewAttemptRow.id == CallReservationRow.reflow_review_attempt_id,
            ReflowReviewAttemptRow.investigation_run_id == run.id,
            ReflowReviewJobRow.investigation_run_id == run.id,
            ReflowReviewJobRow.policy_version == "reinvestigation-review-v1",
            ReflowReviewJobRow.source["synthesis_source_sha256"].astext
            == SynthesisJobRow.source_sha256,
            ReflowReviewJobRow.source["parent_attempt_id"].astext
            == CallReservationRow.investigation_attempt_id.cast(String),
        )
    )
    from opsswarm.investigation.reinvestigation_candidate.tables import (
        ReflowCandidateAttemptRow,
        ReflowCandidateJobRow,
    )
    from opsswarm.investigation.reinvestigation_routing.tables import ReflowRouteRow

    reflow_candidate_owner = exists(
        select(ReflowCandidateAttemptRow.id)
        .join(ReflowCandidateJobRow, ReflowCandidateJobRow.id == ReflowCandidateAttemptRow.job_id)
        .join(ReflowRouteRow, ReflowRouteRow.investigation_run_id == ReflowCandidateJobRow.id)
        .where(
            ReflowCandidateAttemptRow.id == CallReservationRow.reflow_candidate_attempt_id,
            ReflowCandidateAttemptRow.investigation_run_id == run.id,
            ReflowCandidateJobRow.investigation_run_id == run.id,
            ReflowCandidateJobRow.policy_version == "reinvestigation-candidate-v1",
            ReflowCandidateJobRow.source["routing_sha256"].astext == ReflowRouteRow.content_sha256,
            ReflowCandidateJobRow.source["parent_attempt_id"].astext
            == CallReservationRow.investigation_attempt_id.cast(String),
        )
    )
    reserved = await session.scalar(
        select(CallReservationRow.id)
        .where(
            CallReservationRow.investigation_run_id == run.id,
            CallReservationRow.status == "reserved",
            or_(
                ~exists(
                    select(InvestigationTerminalHandoffRow.id).where(
                        InvestigationTerminalHandoffRow.investigation_run_id == run.id
                    )
                ),
                not_(
                    or_(
                        and_(
                            CallReservationRow.operation == "human_review",
                            CallReservationRow.human_review_attempt_id.is_not(None),
                            human_owner,
                        ),
                        and_(
                            CallReservationRow.operation == "evaluate_reinvestigation_candidate",
                            CallReservationRow.reflow_candidate_attempt_id.is_not(None),
                            reflow_candidate_owner,
                        ),
                        and_(
                            CallReservationRow.operation == "review_reinvestigation",
                            CallReservationRow.reflow_review_attempt_id.is_not(None),
                            review_owner,
                        ),
                        and_(
                            CallReservationRow.operation == "synthesize_reinvestigation",
                            CallReservationRow.reflow_synthesis_attempt_id.is_not(None),
                            synthesis_owner,
                        ),
                        and_(
                            CallReservationRow.operation.in_(
                                ("collect_reinvestigation", "analyze_reinvestigation")
                            ),
                            CallReservationRow.reflow_task_attempt_id.is_not(None),
                            execution_owner,
                        ),
                        and_(
                            CallReservationRow.operation == "coordinate_reinvestigation",
                            CallReservationRow.reinvestigation_attempt_id.is_not(None),
                            reflow_owner,
                        ),
                        and_(
                            CallReservationRow.operation == "evaluate_candidate",
                            CallReservationRow.candidate_attempt_id.is_not(None),
                            candidate_owner,
                        ),
                    )
                ),
            ),
        )
        .limit(1)
    )
    budget_blocked = unreviewed_round_id is not None
    if (
        not rounds
        or rounds[-1].id != (unreviewed_round_id or route.round_id)
        or budget_blocked
        != (unreviewed_hypothesis_id is not None or synthesis_input_rejection is not None)
        or (unreviewed_hypothesis_id is not None and synthesis_input_rejection is not None)
        or (budget_blocked and handoff_at is None)
        or (not budget_blocked and route.decision.route == "follow_up")
        or any(item.status != "completed" for item in rounds)
        or unfinished is not None
        or reserved is not None
    ):
        raise TaskFactConflict(
            "handoff_not_terminal", "只有无未完成工作和在途调用的最高轮终端可交接"
        )
    if unreviewed_hypothesis_id is not None:
        assert handoff_at is not None
        await validate_review_budget_source(
            session,
            run,
            route,
            rounds[-1],
            unreviewed_hypothesis_id,
            handoff_at,
        )
    if synthesis_input_rejection is not None:
        assert handoff_at is not None
        await validate_synthesis_input_source(
            session, run, route, rounds[-1], synthesis_input_rejection, handoff_at
        )
    return route


async def _handoff_source(
    session: AsyncSession,
    run: InvestigationRunRow,
    route_id: UUID | None,
    source_hash: str,
    *,
    round_id: UUID | None,
    hypothesis_id: UUID | None,
    rejection: SynthesisInputRejection | None,
    insufficient: InsufficientEvidence | None,
    now: datetime,
) -> tuple[Literal["await_human", "candidate_evaluation"], datetime]:
    if insufficient is not None:
        if route_id is not None or round_id is None or hypothesis_id is not None or rejection:
            raise TaskFactConflict("handoff_source_invalid", "证据不足交接来源字段不一致")
        await validate_insufficient_source(session, run, round_id, source_hash, insufficient, now)
        return "await_human", now
    if route_id is None:
        raise TaskFactConflict("handoff_source_invalid", "交接缺少审查路由")
    route = await terminal_source(
        session,
        run,
        route_id,
        source_hash,
        unreviewed_round_id=round_id,
        unreviewed_hypothesis_id=hypothesis_id,
        synthesis_input_rejection=rejection,
        handoff_at=now,
    )
    destination = "await_human" if round_id is not None else route.decision.route
    assert destination != "follow_up"
    return destination, route.created_at


async def validated_handoff(
    session: AsyncSession, row: InvestigationTerminalHandoffRow
) -> TerminalHandoffRecord:
    try:
        record = TerminalHandoffRecord.model_validate(row, from_attributes=True)
    except ValueError as error:
        raise TaskFactConflict("handoff_integrity_violation", "交接内容无法通过结构校验") from error
    run = await session.get(InvestigationRunRow, record.investigation_run_id)
    parent = await session.get(InvestigationAttemptRow, record.investigation_attempt_id)
    work = await session.scalar(
        select(WorkItemRow).where(WorkItemRow.investigation_run_id == record.investigation_run_id)
    )
    if run is None or parent is None or work is None:
        raise TaskFactConflict("handoff_integrity_violation", "交接所属运行、任务或尝试不存在")
    destination, source_time = await _handoff_source(
        session,
        run,
        record.source_review_route_id,
        record.source_sha256,
        round_id=record.unreviewed_round_id,
        hypothesis_id=record.unreviewed_hypothesis_id,
        rejection=record.synthesis_input_rejection,
        insufficient=record.insufficient_evidence,
        now=record.created_at,
    )
    from opsswarm.investigation.human_wait.validation import validated_wait_events

    events = (
        await validated_wait_events(session, record) if record.destination == "await_human" else ()
    )
    cancellation = events[-1] if events and events[-1].action == "cancel" else None
    expected_status = "cancelled" if cancellation else waiting_status(record.destination)
    expected_completion = cancellation.created_at if cancellation else None
    if run.status == "settled":
        from opsswarm.investigation.settlement.parent_state import parent_settlement

        settlement = await parent_settlement(session, run)
        if cancellation is not None or settlement.handoff_id != record.id:
            raise TaskFactConflict("handoff_integrity_violation", "收尾与原交接或取消状态冲突")
        expected_status, expected_completion = "settled", settlement.created_at
    if (
        record.id != uuid5(run.id, "terminal-handoff:v1")
        or record.destination != destination
        or record.created_at < source_time
        or parent.investigation_run_id != run.id
        or parent.work_item_id != work.id
        or parent.status != "handed_off"
        or not parent.started_at <= record.created_at < parent.lease_expires_at
        or parent.finished_at != record.created_at
        or parent.will_retry is not False
        or work.status != "completed"
        or work.completed_at != record.created_at
        or work.lease_token is not None
        or work.locked_by is not None
        or work.locked_until is not None
        or run.status != expected_status
        or run.completed_at != expected_completion
        or run.result is not None
        or run.metrics is not None
    ):
        raise TaskFactConflict("handoff_integrity_violation", "交接与业务状态或来源不一致")
    return record


class TerminalHandoffStore:
    """交接保存独立于旧根因成功结算，提交后不再占用 Worker。"""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._factory = session_factory

    async def get(self, run_id: UUID) -> TerminalHandoffRecord | None:
        async with self._factory() as session, session.begin():
            # 与人工命令共享父工作项锁，避免取消提交跨越来源与当前状态的读取。
            await session.scalar(
                select(WorkItemRow)
                .where(WorkItemRow.investigation_run_id == run_id)
                .with_for_update(read=True)
            )
            if await session.get(InvestigationRunRow, run_id) is None:
                raise InvestigationRunNotFound(run_id)
            row = await session.scalar(
                select(InvestigationTerminalHandoffRow).where(
                    InvestigationTerminalHandoffRow.investigation_run_id == run_id
                )
            )
            return await validated_handoff(session, row) if row is not None else None

    async def handoff(
        self,
        work_item_id: UUID,
        *,
        lease_token: UUID,
        source_review_route_id: UUID | None,
        source_sha256: str,
        model_name: str,
        usage: ModelUsageTelemetry,
        clock: Callable[[], datetime],
        unreviewed_round_id: UUID | None = None,
        unreviewed_hypothesis_id: UUID | None = None,
        synthesis_input_rejection: SynthesisInputRejection | None = None,
        insufficient_evidence: InsufficientEvidence | None = None,
    ) -> TerminalHandoffRecord:
        rejection = (
            synthesis_input_rejection.model_dump(mode="json") if synthesis_input_rejection else None
        )
        insufficient = (
            insufficient_evidence.model_dump(mode="json") if insufficient_evidence else None
        )
        async with self._factory() as session, session.begin():
            work = await session.scalar(
                select(WorkItemRow).where(WorkItemRow.id == work_item_id).with_for_update()
            )
            if work is None:
                raise WorkItemNotFound(work_item_id)
            run = await session.get(InvestigationRunRow, work.investigation_run_id)
            if run is None:
                raise InvestigationRunNotFound(work.investigation_run_id)
            parent = await session.scalar(
                select(InvestigationAttemptRow)
                .where(
                    InvestigationAttemptRow.work_item_id == work.id,
                    InvestigationAttemptRow.lease_token == lease_token,
                )
                .with_for_update()
            )
            existing = await session.scalar(
                select(InvestigationTerminalHandoffRow).where(
                    InvestigationTerminalHandoffRow.investigation_run_id == run.id
                )
            )
            if existing is not None:
                if (
                    parent is None
                    or existing.investigation_attempt_id != parent.id
                    or existing.source_review_route_id != source_review_route_id
                    or existing.source_sha256 != source_sha256
                    or existing.unreviewed_round_id != unreviewed_round_id
                    or existing.unreviewed_hypothesis_id != unreviewed_hypothesis_id
                    or existing.synthesis_input_rejection != rejection
                    or existing.insufficient_evidence != insufficient
                    or parent.model_name != model_name.strip()
                    or any(
                        getattr(parent, name) != value for name, value in usage.model_dump().items()
                    )
                ):
                    raise TaskFactConflict(
                        "handoff_conflict", "交接已存在，拒绝不同来源或尝试的重复命令"
                    )
                return await validated_handoff(session, existing)
            require_lease(work, lease_token, normalized_now(clock))
            lease_deadline = work.locked_until
            incident = await session.scalar(
                select(IncidentRow).where(IncidentRow.id == run.incident_id).with_for_update()
            )
            if (
                run.status != "running"
                or parent is None
                or parent.status != "running"
                or incident is None
                or incident.status != "investigating"
            ):
                raise WorkItemLeaseLost(work.id)
            destination, source_time = await _handoff_source(
                session,
                run,
                source_review_route_id,
                source_sha256,
                round_id=unreviewed_round_id,
                hypothesis_id=unreviewed_hypothesis_id,
                rejection=synthesis_input_rejection,
                insufficient=insufficient_evidence,
                now=normalized_now(clock),
            )
            now = normalized_now(clock)
            require_lease(work, lease_token, now)
            if now < source_time:
                raise TaskFactConflict("handoff_source_invalid", "交接不能早于来源路由")
            version = "terminal-handoff-v1"
            if insufficient_evidence is not None:
                version = INSUFFICIENT_EVIDENCE_HANDOFF
            elif synthesis_input_rejection is not None:
                version = SYNTHESIS_INPUT_HANDOFF_VERSION
            elif unreviewed_hypothesis_id is not None:
                version = BUDGET_HANDOFF_VERSION
            row = InvestigationTerminalHandoffRow(
                id=uuid5(run.id, "terminal-handoff:v1"),
                investigation_run_id=run.id,
                investigation_attempt_id=parent.id,
                source_review_route_id=source_review_route_id,
                source_sha256=source_sha256,
                version=version,
                destination=destination,
                created_at=now,
                unreviewed_round_id=unreviewed_round_id,
                unreviewed_hypothesis_id=unreviewed_hypothesis_id,
                synthesis_input_rejection=rejection,
                insufficient_evidence=insufficient,
            )
            session.add(row)
            # 原生准入护栏先核对尚未释放的租约；延迟约束核对整笔事务的最终状态。
            await session.flush()
            finalize_attempt(
                parent,
                status=InvestigationAttemptStatus.HANDED_OFF,
                occurred_at=now,
                usage=usage,
                will_retry=False,
                error=None,
                model_name=model_name,
            )
            work.status = "completed"
            work.locked_by = work.locked_until = work.lease_token = None
            work.last_error = None
            work.completed_at = work.updated_at = now
            run.status = waiting_status(destination)
            run.model_name = model_name.strip()
            run.last_error = None
            run.updated_at = now
            await append_task_event(session, run.id, event_type="run.handed_off", occurred_at=now)
            await session.flush()
            # 租约已清空，仍须按保存的截止时间拒绝写入阶段耗时后的迟到提交。
            if lease_deadline is None or normalized_now(clock) >= lease_deadline:
                raise WorkItemLeaseLost(work.id)
            return TerminalHandoffRecord.model_validate(row, from_attributes=True)
