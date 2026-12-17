"""调查创建、完成与 PostgreSQL 租约事务，保留原查询入口。"""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4, uuid5

from sqlalchemy import and_, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from opsswarm.agents.memory.evidence_duplicates import DEDUP_POLICY as EVIDENCE_HISTORY_POLICY
from opsswarm.experience.context_policy import CoordinationExperiencePolicy
from opsswarm.incidents import IncidentAction, IncidentActor
from opsswarm.incidents.persistence.repository import transition_incident_in_session
from opsswarm.incidents.persistence.tables import IncidentRow
from opsswarm.investigation.attempts import (
    InvestigationAttemptStatus,
    ModelPricing,
    ModelUsageTelemetry,
)
from opsswarm.investigation.budget.contracts import CallBudgetPolicy
from opsswarm.investigation.budget.model_contracts import ModelBudgetPolicy
from opsswarm.investigation.budget.settlement import close_open_reservations
from opsswarm.investigation.challenge import validate_hypothesis_challenge
from opsswarm.investigation.context.alert_title import project_alert_title, request_for_model
from opsswarm.investigation.context.contracts import (
    ContextPolicyVersion,
)
from opsswarm.investigation.context.evidence_pages import PAGE_READ_POLICY
from opsswarm.investigation.context.review_policy import (
    REVIEW_EVIDENCE_POLICIES,
    ReviewEvidencePolicy,
)
from opsswarm.investigation.context.selection import (
    resolve_context_policy,
    select_context_prompt,
)
from opsswarm.investigation.context.summary_policy import SUMMARY_INPUT_POLICY, SummaryInputPolicy
from opsswarm.investigation.coordination.contracts import (
    COORDINATION_ROLE_KEYS,
    CoordinationInputPolicy,
    CoordinationPolicy,
)
from opsswarm.investigation.coordination.hashing import coordination_hash
from opsswarm.investigation.coordination.tables import InvestigationCoordinationPolicyRow
from opsswarm.investigation.errors import (
    GraphThreadIdMismatch,
    InvestigationRunNotFound,
    UnsupportedInvestigationTarget,
    WorkItemLeaseLost,
    WorkItemNotFound,
)
from opsswarm.investigation.graph_thread import build_graph_thread_id
from opsswarm.investigation.handoff.contracts import TerminalHandoffRecord
from opsswarm.investigation.loop.correction import (
    CORRECTION_POLICIES,
    REPORT_TOOL_CORRECTION,
    CorrectionPolicy,
)
from opsswarm.investigation.loop.repetition import (
    EVIDENCE_REPEAT_POLICY,
    PAGE_REPEAT_POLICY,
    REPEAT_READ_HINT,
    RepeatReadHintPolicy,
)
from opsswarm.investigation.models import (
    EvidenceObservation,
    HypothesisChallenge,
    InvestigationArtifacts,
    InvestigationDataSourceMode,
    InvestigationMetrics,
    InvestigationMode,
    InvestigationRunResult,
    InvestigationRunStatus,
    SpecialistReport,
    WorkItemError,
    WorkItemKind,
    WorkItemStatus,
)
from opsswarm.investigation.persistence.attempt_settlement import finalize_attempt
from opsswarm.investigation.persistence.queries import (
    InvestigationQueries,
    load_start_coordination_policy,
)
from opsswarm.investigation.persistence.record_mapping import (
    stored_attempt,
    stored_run,
    stored_work_item,
)
from opsswarm.investigation.persistence.records import (
    ClaimedInvestigation,
    StartedInvestigation,
    StoredEvidenceBoard,
    StoredInvestigationAttempt,
    StoredInvestigationRun,
    StoredWorkItem,
)
from opsswarm.investigation.persistence.tables import (
    EvidenceItemRow,
    HypothesisEvidenceRow,
    HypothesisRow,
    InvestigationAttemptRow,
    InvestigationRunRow,
    SpecialistReportEvidenceRow,
    SpecialistReportRow,
    WorkItemRow,
)
from opsswarm.investigation.prompt_versions import (
    MULTI_AGENT_PROMPT_VERSION as CURRENT_MULTI_AGENT_PROMPT_VERSION,
)
from opsswarm.investigation.prompt_versions import (
    SINGLE_AGENT_PROMPT_VERSION as CURRENT_SINGLE_AGENT_PROMPT_VERSION,
)
from opsswarm.investigation.reinvestigation_coordination.projection import (
    COMPACT_PROJECTION_POLICY as REFLOW_INPUT_POLICY,
)
from opsswarm.investigation.review.contracts import FOLLOW_UP_SCOPE_POLICY
from opsswarm.investigation.synthesis.abstention import SYNTHESIS_OUTCOME_POLICY
from opsswarm.investigation.tasks.settlement import (
    has_terminal_task_failure,
    interrupt_tasks,
    require_complete_results,
)
from opsswarm.investigation.workflow_versions import (
    FROZEN_DYNAMIC_INVESTIGATION_GRAPH_VERSION,
    LIVE_DYNAMIC_INVESTIGATION_GRAPH_VERSION,
    InvestigationGraphVersion,
    WorkflowVersion,
    validate_workflow_route,
)
from opsswarm.investigation.working_summary.contracts import PAGE_SUMMARY_VERSION
from opsswarm.observability import TraceContextCarrier

DEFAULT_PROMPT_VERSION = CURRENT_SINGLE_AGENT_PROMPT_VERSION
MULTI_AGENT_PROMPT_VERSION = CURRENT_MULTI_AGENT_PROMPT_VERSION

_PROMPT_VERSION_BY_MODE = {
    InvestigationMode.SINGLE_AGENT: DEFAULT_PROMPT_VERSION,
    InvestigationMode.MULTI_AGENT: MULTI_AGENT_PROMPT_VERSION,
}
_WORK_KIND_BY_MODE = {
    InvestigationMode.SINGLE_AGENT: WorkItemKind.RUN_SINGLE_AGENT_INVESTIGATION,
    InvestigationMode.MULTI_AGENT: WorkItemKind.RUN_MULTI_AGENT_INVESTIGATION,
}


class InvestigationStore:
    """原子创建调查任务，并提供带租约令牌的 Worker 状态迁移。"""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        summary_input_policy: SummaryInputPolicy | None = SUMMARY_INPUT_POLICY,
        coordination_input_policy: CoordinationInputPolicy | None = COORDINATION_ROLE_KEYS,
        specialist_correction_policy: CorrectionPolicy | None = REPORT_TOOL_CORRECTION,
        synthesis_outcome: bool = True,
        follow_up_scope: bool = True,
    ) -> None:
        if summary_input_policy not in (None, SUMMARY_INPUT_POLICY):
            raise ValueError("根摘要投影策略不受支持")
        self._summary_input_policy = summary_input_policy
        if coordination_input_policy not in (None, COORDINATION_ROLE_KEYS):
            raise ValueError("协调输入策略不受支持")
        self._coordination_input_policy = coordination_input_policy
        if specialist_correction_policy not in (None, *CORRECTION_POLICIES):
            raise ValueError("专业纠正策略不受支持")
        self._specialist_correction_policy = specialist_correction_policy
        self._synthesis_outcome = synthesis_outcome
        self._follow_up_scope = follow_up_scope
        self._session_factory = session_factory
        self._queries = InvestigationQueries(session_factory)

    async def get_terminal_handoff(self, run_id: UUID) -> TerminalHandoffRecord | None:
        """交接查询独立重建来源，不读取工作流 checkpoint。"""

        return await self._queries.get_terminal_handoff(run_id)

    async def start_investigation(
        self,
        incident_id: UUID,
        *,
        expected_version: int,
        occurred_at: datetime,
        actor: IncidentActor,
        reason: str,
        max_attempts: int = 3,
        mode: InvestigationMode = InvestigationMode.SINGLE_AGENT,
        workflow_version: WorkflowVersion = WorkflowVersion.V1,
        call_budget: CallBudgetPolicy | None = None,
        model_budget: ModelBudgetPolicy | None = None,
        context_policy_version: ContextPolicyVersion | None = None,
        evidence_read_policy: Literal["evidence-page-v1"] | None = None,
        review_evidence_policy: ReviewEvidencePolicy | None = None,
        repeat_read_hint_policy: RepeatReadHintPolicy | None = None,
        coordination_policy: CoordinationPolicy | None = None,
        coordination_experience_policy_version: CoordinationExperiencePolicy | None = None,
        data_source_mode: InvestigationDataSourceMode = InvestigationDataSourceMode.FROZEN,
        trace_context: TraceContextCarrier | None = None,
    ) -> StartedInvestigation:
        """在同一事务中迁移 Incident、创建运行并投递持久任务。"""

        occurred_at = _normalize_time(occurred_at, field_name="occurred_at")
        validate_workflow_route(workflow_version, mode, data_source_mode)
        if evidence_read_policy is not None and (
            evidence_read_policy != PAGE_READ_POLICY
            or workflow_version is not WorkflowVersion.V3
            or data_source_mode is not InvestigationDataSourceMode.LIVE
            or EVIDENCE_HISTORY_POLICY != "evidence-history-dedup-v2"
        ):
            raise ValueError("分页只支持当前现场 v3 的固定历史策略")
        if (call_budget is not None or model_budget is not None) and workflow_version not in (
            WorkflowVersion.V2,
            WorkflowVersion.V3,
        ):
            raise ValueError("只有 v2 或 v3 调查允许配置调用预算")
        if coordination_policy is not None and workflow_version is not WorkflowVersion.V3:
            raise ValueError("显式协调策略只支持 v3 调查")
        context_policy_version = resolve_context_policy(
            workflow_version,
            model_budget,
            context_policy_version,
        )
        if repeat_read_hint_policy is not None and (
            repeat_read_hint_policy != REPEAT_READ_HINT
            or workflow_version is not WorkflowVersion.V3
            or data_source_mode is not InvestigationDataSourceMode.LIVE
            or context_policy_version != "summary-context-v1"
            or EVIDENCE_HISTORY_POLICY != "evidence-history-dedup-v2"
            or (evidence_read_policy is None and EVIDENCE_REPEAT_POLICY != "evidence-repeat-v1")
        ):
            raise ValueError("重复读取提醒只支持已固定重复准入的现场 v3")
        if review_evidence_policy is not None and (
            review_evidence_policy not in REVIEW_EVIDENCE_POLICIES
            or workflow_version is not WorkflowVersion.V3
            or data_source_mode is not InvestigationDataSourceMode.LIVE
            or context_policy_version != "summary-context-v1"
            or self._summary_input_policy != SUMMARY_INPUT_POLICY
        ):
            raise ValueError("可选审查证据策略只支持当前现场 v3 的根摘要")
        if coordination_experience_policy_version is not None:
            if coordination_experience_policy_version != "coordination-experience-v1":
                raise ValueError("不支持的协调经验上下文策略")
            if (
                workflow_version is not WorkflowVersion.V3
                or context_policy_version != "summary-context-v1"
                or model_budget is None
                or model_budget.profile.structured_output_method != "function_calling"
            ):
                raise ValueError("协调经验上下文只支持当前 v3 调查")
        if workflow_version in (WorkflowVersion.V2, WorkflowVersion.V3):
            call_budget = call_budget or CallBudgetPolicy()
        if workflow_version is WorkflowVersion.V3:
            coordination_policy = coordination_policy or CoordinationPolicy()
        if not 1 <= max_attempts <= 10:
            raise ValueError("max_attempts 必须在 1 到 10 之间")

        async with self._session_factory() as session, session.begin():
            incident = await transition_incident_in_session(
                session,
                incident_id,
                action=IncidentAction.START_INVESTIGATION,
                expected_version=expected_version,
                occurred_at=occurred_at,
                actor=actor,
                reason=reason,
            )
            run_id = uuid4()
            live_v2 = (
                workflow_version is WorkflowVersion.V2
                and data_source_mode is InvestigationDataSourceMode.LIVE
            )
            live_v3 = (
                workflow_version is WorkflowVersion.V3
                and data_source_mode is InvestigationDataSourceMode.LIVE
            )
            if live_v3:
                if incident.incident.service_name != "order-service":
                    raise UnsupportedInvestigationTarget(incident.incident.service_name)
                resolved_evidence_policy = "task-evidence-live-dynamic-mcp-v1"
            elif live_v2:
                resolved_evidence_policy = "task-evidence-live-mcp-v1"
            elif workflow_version in (WorkflowVersion.V2, WorkflowVersion.V3):
                resolved_evidence_policy = "task-evidence-v1"
            else:
                resolved_evidence_policy = None
            read_policy = evidence_read_policy
            title_view = project_alert_title(incident.incident.title) if live_v3 else None
            run_row = InvestigationRunRow(
                id=run_id,
                incident_id=incident_id,
                mode=mode.value,
                data_source_mode=data_source_mode.value,
                status=InvestigationRunStatus.QUEUED.value,
                prompt_version=select_context_prompt(
                    context_policy_version,
                    _PROMPT_VERSION_BY_MODE[mode],
                ),
                workflow_version=workflow_version.value,
                graph_version=(
                    LIVE_DYNAMIC_INVESTIGATION_GRAPH_VERSION
                    if live_v3
                    else FROZEN_DYNAMIC_INVESTIGATION_GRAPH_VERSION
                    if workflow_version is WorkflowVersion.V3
                    else None
                ),
                coordination_policy_version=(
                    coordination_policy.version if coordination_policy is not None else None
                ),
                coordination_experience_policy_version=(coordination_experience_policy_version),
                call_budget=call_budget.model_dump(mode="json") if call_budget else None,
                model_budget=model_budget.model_dump(mode="json") if model_budget else None,
                alert_title_view=title_view.model_dump(mode="json") if title_view else None,
                reflow_input_policy=REFLOW_INPUT_POLICY if live_v3 else None,
                evidence_history_policy=EVIDENCE_HISTORY_POLICY if live_v3 else None,
                evidence_read_policy=read_policy,
                follow_up_scope_policy=FOLLOW_UP_SCOPE_POLICY
                if live_v3 and self._follow_up_scope
                else None,
                synthesis_outcome_policy=SYNTHESIS_OUTCOME_POLICY
                if live_v3 and self._synthesis_outcome
                else None,
                summary_input_policy=self._summary_input_policy if live_v3 else None,
                coordination_input_policy=self._coordination_input_policy if live_v3 else None,
                specialist_correction_policy=self._specialist_correction_policy
                if live_v3
                else None,
                review_evidence_policy=review_evidence_policy,
                repeat_read_hint_policy=repeat_read_hint_policy,
                evidence_repeat_policy=PAGE_REPEAT_POLICY
                if read_policy
                else EVIDENCE_REPEAT_POLICY
                if live_v3
                else None,
                context_policy_version=context_policy_version,
                working_summary_policy_version=PAGE_SUMMARY_VERSION
                if read_policy
                else "task-working-summary-v1"
                if context_policy_version in ("evidence-read-v1", "summary-context-v1")
                else None,
                observation_cutoff_at=occurred_at.replace(microsecond=0)
                if live_v2 or live_v3
                else None,
                evidence_policy_version=resolved_evidence_policy,
                graph_thread_id=(
                    build_graph_thread_id(run_id) if mode is InvestigationMode.MULTI_AGENT else None
                ),
                model_name=None,
                result=None,
                metrics=None,
                last_error=None,
                created_at=occurred_at,
                started_at=None,
                completed_at=None,
                updated_at=occurred_at,
            )
            work_row = WorkItemRow(
                id=uuid4(),
                investigation_run_id=run_row.id,
                kind=_WORK_KIND_BY_MODE[mode].value,
                status=WorkItemStatus.PENDING.value,
                idempotency_key=f"start-investigation:{incident_id}:{incident.incident.version}",
                available_at=occurred_at,
                locked_by=None,
                locked_until=None,
                lease_token=None,
                attempt_count=0,
                max_attempts=max_attempts,
                last_error=None,
                trace_context=(
                    trace_context.model_dump(mode="json", exclude_none=True)
                    if trace_context is not None
                    else None
                ),
                created_at=occurred_at,
                updated_at=occurred_at,
                completed_at=None,
            )
            session.add_all([run_row, work_row])
            await session.flush()
            if coordination_policy is not None:
                session.add(
                    InvestigationCoordinationPolicyRow(
                        investigation_run_id=run_id,
                        version=coordination_policy.version,
                        policy=coordination_policy.model_dump(mode="json"),
                        content_sha256=coordination_hash(coordination_policy),
                        created_at=occurred_at,
                    )
                )
                await session.flush()
            return StartedInvestigation(
                incident=incident,
                run=stored_run(run_row, coordination_policy=coordination_policy),
                work_item=stored_work_item(work_row),
            )

    async def get_run(self, run_id: UUID) -> StoredInvestigationRun:
        """读取一个调查运行。"""

        return await self._queries.get_run(run_id)

    async def get_evidence_board(self, run_id: UUID) -> StoredEvidenceBoard:
        """读取按稳定顺序组装的证据、专业报告及其引用。"""

        return await self._queries.get_evidence_board(run_id)

    async def get_work_item(self, work_item_id: UUID) -> StoredWorkItem:
        """读取一个持久任务。"""

        return await self._queries.get_work_item(work_item_id)

    async def list_attempts(self, run_id: UUID) -> tuple[StoredInvestigationAttempt, ...]:
        """按尝试序号读取一次调查的完整 Worker 历史。"""

        return await self._queries.list_attempts(run_id)

    async def ensure_graph_thread_id(
        self,
        run_id: UUID,
        *,
        occurred_at: datetime,
    ) -> StoredInvestigationRun:
        """幂等地把业务运行绑定到由运行 ID 推导的 LangGraph thread。"""

        occurred_at = _normalize_time(occurred_at, field_name="occurred_at")
        expected_thread_id = build_graph_thread_id(run_id)
        async with self._session_factory() as session, session.begin():
            row = await session.scalar(
                select(InvestigationRunRow)
                .where(InvestigationRunRow.id == run_id)
                .with_for_update()
            )
            if row is None:
                raise InvestigationRunNotFound(run_id)
            if occurred_at < row.updated_at:
                raise ValueError("graph_thread_id 绑定时间不能早于调查运行当前更新时间")
            if row.graph_thread_id is None:
                row.graph_thread_id = expected_thread_id
                row.updated_at = occurred_at
                await session.flush()
            elif row.graph_thread_id != expected_thread_id:
                raise GraphThreadIdMismatch(f"调查运行 {run_id} 已关联到不匹配的 graph_thread_id")
            return stored_run(
                row,
                coordination_policy=await load_start_coordination_policy(session, row),
            )

    async def claim_next(
        self,
        *,
        worker_id: str,
        occurred_at: datetime,
        lease_duration: timedelta,
        data_source_mode: InvestigationDataSourceMode = InvestigationDataSourceMode.FROZEN,
        supported_workflow_versions: tuple[WorkflowVersion, ...] = (
            WorkflowVersion.V1,
            WorkflowVersion.V2,
        ),
        supported_dynamic_graph_versions: tuple[InvestigationGraphVersion, ...] | None = None,
        model_name: str | None = None,
        model_pricing: ModelPricing | None = None,
    ) -> ClaimedInvestigation | None:
        """跳过其他 Worker 已锁定任务，并接管到期租约。"""

        worker_id = _normalize_worker_id(worker_id)
        model_name = _normalize_optional_model_name(model_name)
        occurred_at = _normalize_time(occurred_at, field_name="occurred_at")
        if not timedelta(seconds=1) <= lease_duration <= timedelta(minutes=30):
            raise ValueError("lease_duration 必须在 1 秒到 30 分钟之间")
        if not supported_workflow_versions:
            raise ValueError("supported_workflow_versions 不能为空")
        supported_values = tuple(dict.fromkeys(item.value for item in supported_workflow_versions))

        async with self._session_factory() as session, session.begin():
            for _ in range(100):
                row = await session.scalar(
                    select(WorkItemRow)
                    .join(
                        InvestigationRunRow,
                        InvestigationRunRow.id == WorkItemRow.investigation_run_id,
                    )
                    .where(
                        InvestigationRunRow.data_source_mode == data_source_mode.value,
                        InvestigationRunRow.workflow_version.in_(supported_values),
                        or_(
                            InvestigationRunRow.workflow_version != WorkflowVersion.V3.value,
                            InvestigationRunRow.graph_version.in_(supported_dynamic_graph_versions),
                        )
                        if supported_dynamic_graph_versions is not None
                        else true(),
                        or_(
                            and_(
                                WorkItemRow.status == WorkItemStatus.PENDING.value,
                                WorkItemRow.available_at <= occurred_at,
                                WorkItemRow.attempt_count < WorkItemRow.max_attempts,
                            ),
                            and_(
                                WorkItemRow.status == WorkItemStatus.RUNNING.value,
                                WorkItemRow.locked_until <= occurred_at,
                            ),
                        ),
                    )
                    .order_by(WorkItemRow.available_at, WorkItemRow.created_at)
                    .with_for_update(skip_locked=True)
                    .limit(1)
                )
                if row is None:
                    return None

                run_row = await _require_run(session, row.investigation_run_id)
                if row.status == WorkItemStatus.RUNNING.value:
                    await close_open_reservations(session, run_row.id, occurred_at)
                    await interrupt_tasks(
                        session,
                        run_row.id,
                        now=occurred_at,
                        will_retry=row.attempt_count < row.max_attempts,
                        expired=True,
                    )
                    await _expire_current_attempt(
                        session,
                        row,
                        occurred_at=occurred_at,
                        will_retry=row.attempt_count < row.max_attempts,
                    )
                if row.attempt_count >= row.max_attempts:
                    error = WorkItemError(
                        error_code="lease_expired_after_max_attempts",
                        message="最后一次处理租约到期，任务无法安全确认完成。",
                    )
                    _mark_terminal_failure(row, run_row, error=error, occurred_at=occurred_at)
                    continue

                lease_token = uuid4()
                lease_expires_at = occurred_at + lease_duration
                row.status = WorkItemStatus.RUNNING.value
                row.locked_by = worker_id
                row.locked_until = lease_expires_at
                row.lease_token = lease_token
                row.attempt_count += 1
                row.updated_at = occurred_at
                run_row.status = InvestigationRunStatus.RUNNING.value
                run_row.started_at = run_row.started_at or occurred_at
                run_row.updated_at = occurred_at

                incident_row = await session.get(IncidentRow, run_row.incident_id)
                if incident_row is None:
                    raise RuntimeError(f"调查运行关联的 Incident 不存在：{run_row.incident_id}")
                attempt_row = InvestigationAttemptRow(
                    id=uuid4(),
                    investigation_run_id=run_row.id,
                    work_item_id=row.id,
                    attempt_number=row.attempt_count,
                    lease_token=lease_token,
                    status=InvestigationAttemptStatus.RUNNING.value,
                    worker_id=worker_id,
                    model_name=model_name,
                    input_cost_per_million_usd=(
                        model_pricing.input_cost_per_million_usd
                        if model_pricing is not None
                        else None
                    ),
                    output_cost_per_million_usd=(
                        model_pricing.output_cost_per_million_usd
                        if model_pricing is not None
                        else None
                    ),
                    model_request_count=0,
                    usage_complete=False,
                    input_tokens=0,
                    output_tokens=0,
                    total_tokens=0,
                    estimated_cost_usd=None,
                    started_at=occurred_at,
                    lease_expires_at=lease_expires_at,
                    finished_at=None,
                    duration_ms=None,
                    will_retry=None,
                    error_code=None,
                    error_message=None,
                )
                session.add(attempt_row)
                await session.flush()
                return ClaimedInvestigation(
                    run=stored_run(
                        run_row,
                        coordination_policy=await load_start_coordination_policy(session, run_row),
                    ),
                    work_item=stored_work_item(row),
                    attempt=stored_attempt(attempt_row),
                    request=request_for_model(incident_row, run_row.alert_title_view),
                )

        raise RuntimeError("单次领取清理了过多耗尽任务，请再次轮询")

    async def complete(
        self,
        work_item_id: UUID,
        *,
        lease_token: UUID,
        occurred_at: datetime,
        result: InvestigationRunResult,
        evidence_items: tuple[EvidenceObservation, ...],
        specialist_reports: tuple[SpecialistReport, ...],
        hypothesis_challenge: HypothesisChallenge,
        metrics: InvestigationMetrics | None,
        model_name: str,
        usage: ModelUsageTelemetry | None = None,
    ) -> StoredInvestigationRun:
        """只有当前有效租约可以提交最终结构化结果。"""

        occurred_at = _normalize_time(occurred_at, field_name="occurred_at")
        model_name = model_name.strip()
        if not model_name or len(model_name) > 200:
            raise ValueError("model_name 长度必须在 1 到 200 之间")
        artifacts = InvestigationArtifacts(
            result=result,
            evidence_items=evidence_items,
            specialist_reports=specialist_reports,
        )
        validate_hypothesis_challenge(artifacts, hypothesis_challenge)
        usage = usage or ModelUsageTelemetry()

        async with self._session_factory() as session, session.begin():
            work_row = await _locked_work_item(session, work_item_id)
            _require_valid_lease(work_row, lease_token=lease_token, occurred_at=occurred_at)
            run_row = await _require_run(session, work_row.investigation_run_id)
            if run_row.workflow_version == WorkflowVersion.V3.value:
                raise ValueError("v3 必须提交终端交接，不能写入旧调查成功结果")
            if run_row.workflow_version == WorkflowVersion.V2.value:
                await require_complete_results(session, run_row.id, artifacts)
            await interrupt_tasks(
                session, run_row.id, now=occurred_at, will_retry=False, expired=False
            )
            await close_open_reservations(session, run_row.id, occurred_at)
            attempt_row = await _locked_attempt(
                session,
                work_item_id=work_item_id,
                lease_token=lease_token,
            )
            finalize_attempt(
                attempt_row,
                status=InvestigationAttemptStatus.SUCCEEDED,
                occurred_at=occurred_at,
                usage=usage,
                will_retry=False,
                error=None,
                model_name=model_name,
            )

            work_row.status = WorkItemStatus.COMPLETED.value
            work_row.locked_by = None
            work_row.locked_until = None
            work_row.lease_token = None
            work_row.updated_at = occurred_at
            work_row.completed_at = occurred_at
            run_row.status = InvestigationRunStatus.SUCCEEDED.value
            run_row.model_name = model_name
            run_row.result = result.model_dump(mode="json")
            run_row.metrics = metrics.model_dump(mode="json") if metrics is not None else None
            run_row.last_error = None
            run_row.completed_at = occurred_at
            run_row.updated_at = occurred_at
            await _persist_evidence_board(
                session,
                run_id=run_row.id,
                artifacts=artifacts,
                hypothesis_challenge=hypothesis_challenge,
                created_at=occurred_at,
            )
            await session.flush()
            return stored_run(
                run_row,
                coordination_policy=await load_start_coordination_policy(session, run_row),
            )

    async def fail(
        self,
        work_item_id: UUID,
        *,
        lease_token: UUID,
        occurred_at: datetime,
        error: WorkItemError,
        retry_delay: timedelta | None,
        retryable: bool = True,
        usage: ModelUsageTelemetry | None = None,
    ) -> StoredWorkItem:
        """记录失败；允许重试且有剩余次数时延迟，否则进入终态。"""

        occurred_at = _normalize_time(occurred_at, field_name="occurred_at")
        if retry_delay is not None and not timedelta(0) <= retry_delay <= timedelta(hours=1):
            raise ValueError("retry_delay 必须在 0 到 1 小时之间")
        usage = usage or ModelUsageTelemetry()

        async with self._session_factory() as session, session.begin():
            work_row = await _locked_work_item(session, work_item_id)
            _require_valid_lease(work_row, lease_token=lease_token, occurred_at=occurred_at)
            run_row = await _require_run(session, work_row.investigation_run_id)
            terminal_task = await has_terminal_task_failure(session, run_row.id)
            if retryable and terminal_task:
                error = WorkItemError(
                    error_code="specialist_task_terminal_failure",
                    message="专业任务已不可重试或尝试耗尽，停止父任务自动重试",
                )
            can_retry = (
                retryable and not terminal_task and work_row.attempt_count < work_row.max_attempts
            )
            retry_at = None
            if can_retry:
                if retry_delay is None:
                    error = WorkItemError(
                        error_code=error.error_code,
                        message="供应商要求的等待超过本地退避上限，停止父任务自动重试",
                    )
                else:
                    retry_at = occurred_at + retry_delay
                    if run_row.started_at is not None and run_row.call_budget is not None:
                        policy = CallBudgetPolicy.model_validate(run_row.call_budget)
                        deadline = run_row.started_at + timedelta(
                            seconds=policy.max_duration_seconds
                        )
                        if retry_at >= deadline:
                            retry_at = None
                            error = WorkItemError(
                                error_code=error.error_code,
                                message="下一可领取时间达到原调查截止，停止父任务自动重试",
                            )
            will_retry = retry_at is not None
            await close_open_reservations(session, run_row.id, occurred_at)
            await interrupt_tasks(
                session, run_row.id, now=occurred_at, will_retry=will_retry, expired=False
            )
            attempt_row = await _locked_attempt(
                session,
                work_item_id=work_item_id,
                lease_token=lease_token,
            )
            finalize_attempt(
                attempt_row,
                status=InvestigationAttemptStatus.FAILED,
                occurred_at=occurred_at,
                usage=usage,
                will_retry=will_retry,
                error=error,
                model_name=None,
            )
            if retry_at is None:
                _mark_terminal_failure(
                    work_row,
                    run_row,
                    error=error,
                    occurred_at=occurred_at,
                )
            else:
                error_payload = error.model_dump(mode="json")
                work_row.status = WorkItemStatus.PENDING.value
                work_row.available_at = retry_at
                work_row.locked_by = None
                work_row.locked_until = None
                work_row.lease_token = None
                work_row.last_error = error_payload
                work_row.updated_at = occurred_at
                run_row.status = InvestigationRunStatus.QUEUED.value
                run_row.last_error = error_payload
                run_row.updated_at = occurred_at
            await session.flush()
            return stored_work_item(work_row)


async def _persist_evidence_board(
    session: AsyncSession,
    *,
    run_id: UUID,
    artifacts: InvestigationArtifacts,
    hypothesis_challenge: HypothesisChallenge,
    created_at: datetime,
) -> None:
    """在调查完成事务中写入 Evidence Board、主假设和质疑关系。"""

    evidence_rows = {
        item.evidence_id: EvidenceItemRow(
            id=uuid5(run_id, f"evidence:{item.evidence_id}"),
            investigation_run_id=run_id,
            evidence_key=item.evidence_id,
            kind=item.kind.value,
            source=item.source,
            summary=item.summary,
            observed_at=item.observed_at,
            attributes=item.attributes,
            content_hash=_evidence_content_hash(item),
            created_at=created_at,
        )
        for item in artifacts.evidence_items
    }
    report_rows = {
        report.specialist: SpecialistReportRow(
            id=uuid5(run_id, f"specialist-report:{report.specialist.value}"),
            investigation_run_id=run_id,
            specialist=report.specialist.value,
            summary=report.summary,
            findings=list(report.findings),
            confidence=report.confidence,
            created_at=created_at,
        )
        for report in artifacts.specialist_reports
    }
    session.add_all([*evidence_rows.values(), *report_rows.values()])
    await session.flush()

    session.add_all(
        [
            SpecialistReportEvidenceRow(
                investigation_run_id=run_id,
                specialist_report_id=report_rows[report.specialist].id,
                evidence_item_id=evidence_rows[evidence_id].id,
            )
            for report in artifacts.specialist_reports
            for evidence_id in report.evidence_ids
        ]
    )

    hypothesis_row = HypothesisRow(
        id=uuid5(run_id, "hypothesis:primary"),
        investigation_run_id=run_id,
        root_cause=hypothesis_challenge.root_cause.value,
        statement=hypothesis_challenge.statement,
        confidence=hypothesis_challenge.confidence,
        status=hypothesis_challenge.status.value,
        challenge_summary=hypothesis_challenge.summary,
        rule_version=hypothesis_challenge.rule_version,
        created_at=created_at,
    )
    session.add(hypothesis_row)
    await session.flush()
    session.add_all(
        [
            HypothesisEvidenceRow(
                investigation_run_id=run_id,
                hypothesis_id=hypothesis_row.id,
                evidence_item_id=evidence_rows[item.evidence_id].id,
                relation=item.relation.value,
                rule_code=item.rule_code,
                rationale=item.rationale,
                created_at=created_at,
            )
            for item in hypothesis_challenge.evidence_assessments
        ]
    )


def _evidence_content_hash(item: EvidenceObservation) -> str:
    """对规范化内容计算稳定摘要，不把数据库标识或采集时间混入。"""

    canonical = json.dumps(
        item.model_dump(mode="json"),
        allow_nan=False,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _normalize_time(value: datetime, *, field_name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} 必须包含时区")
    return value.astimezone(UTC)


def _normalize_worker_id(worker_id: str) -> str:
    normalized = worker_id.strip()
    if not normalized or len(normalized) > 100:
        raise ValueError("worker_id 长度必须在 1 到 100 之间")
    return normalized


def _normalize_optional_model_name(model_name: str | None) -> str | None:
    if model_name is None:
        return None
    normalized = model_name.strip()
    if not normalized or len(normalized) > 200:
        raise ValueError("model_name 长度必须在 1 到 200 之间")
    return normalized


async def _require_run(session: AsyncSession, run_id: UUID) -> InvestigationRunRow:
    row = await session.get(InvestigationRunRow, run_id)
    if row is None:
        raise InvestigationRunNotFound(run_id)
    return row


async def _locked_work_item(session: AsyncSession, work_item_id: UUID) -> WorkItemRow:
    row = await session.scalar(
        select(WorkItemRow).where(WorkItemRow.id == work_item_id).with_for_update()
    )
    if row is None:
        raise WorkItemNotFound(work_item_id)
    return row


async def _locked_attempt(
    session: AsyncSession,
    *,
    work_item_id: UUID,
    lease_token: UUID,
) -> InvestigationAttemptRow:
    row = await session.scalar(
        select(InvestigationAttemptRow)
        .where(
            InvestigationAttemptRow.work_item_id == work_item_id,
            InvestigationAttemptRow.lease_token == lease_token,
        )
        .with_for_update()
    )
    if row is None or row.status != InvestigationAttemptStatus.RUNNING.value:
        raise WorkItemLeaseLost(work_item_id)
    return row


async def _expire_current_attempt(
    session: AsyncSession,
    work_row: WorkItemRow,
    *,
    occurred_at: datetime,
    will_retry: bool,
) -> None:
    """在接管之前把上一个未结算租约收敛为过期。"""

    if work_row.lease_token is None:
        return
    row = await session.scalar(
        select(InvestigationAttemptRow)
        .where(
            InvestigationAttemptRow.work_item_id == work_row.id,
            InvestigationAttemptRow.lease_token == work_row.lease_token,
        )
        .with_for_update()
    )
    if row is None:
        # 允许迁移前已在运行的历史任务被接管。
        return
    error = WorkItemError(
        error_code="lease_expired",
        message="Worker 租约到期，未能确认本次调查结果。",
    )
    finalize_attempt(
        row,
        status=InvestigationAttemptStatus.LEASE_EXPIRED,
        occurred_at=occurred_at,
        usage=ModelUsageTelemetry(),
        will_retry=will_retry,
        error=error,
        model_name=None,
    )


def _require_valid_lease(
    row: WorkItemRow,
    *,
    lease_token: UUID,
    occurred_at: datetime,
) -> None:
    if (
        row.status != WorkItemStatus.RUNNING.value
        or row.lease_token != lease_token
        or row.locked_until is None
        or row.locked_until <= occurred_at
    ):
        raise WorkItemLeaseLost(row.id)


def _mark_terminal_failure(
    work_row: WorkItemRow,
    run_row: InvestigationRunRow,
    *,
    error: WorkItemError,
    occurred_at: datetime,
) -> None:
    error_payload = error.model_dump(mode="json")
    work_row.status = WorkItemStatus.FAILED.value
    work_row.locked_by = None
    work_row.locked_until = None
    work_row.lease_token = None
    work_row.last_error = error_payload
    work_row.updated_at = occurred_at
    work_row.completed_at = occurred_at
    run_row.status = InvestigationRunStatus.FAILED.value
    run_row.last_error = error_payload
    run_row.completed_at = occurred_at
    run_row.updated_at = occurred_at
