"""单次或常驻领取并处理持久调查任务的 Worker。"""

import asyncio
import logging
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime, timedelta
from random import random
from typing import Protocol
from uuid import UUID

from opentelemetry import trace
from opentelemetry.trace import SpanKind, Status, StatusCode, Tracer
from pydantic import Field

from opsswarm.investigation.attempts import ModelUsageTelemetry
from opsswarm.investigation.budget.contracts import CallBudgetPolicy, CallOperation
from opsswarm.investigation.budget.input_diagnostics import RootInputBudgetExceeded
from opsswarm.investigation.budget.model_contracts import ModelBudgetPolicy
from opsswarm.investigation.context.contracts import ContextPolicyVersion
from opsswarm.investigation.coordination.contracts import CoordinationPolicy
from opsswarm.investigation.errors import ReviewOutputRejected
from opsswarm.investigation.failure_classification import classify_failure
from opsswarm.investigation.handoff.contracts import SynthesisInputRejection
from opsswarm.investigation.handoff.persistence import TerminalHandoffStore
from opsswarm.investigation.models import (
    InvestigationDataSourceMode,
    InvestigationMode,
    InvestigationRequest,
    StrictModel,
    WorkItemError,
    WorkItemKind,
)
from opsswarm.investigation.persistence import InvestigationStore
from opsswarm.investigation.retry_policy import FailureCategory, FailureDecision, choose_retry_delay
from opsswarm.investigation.review.policy import ReviewEvidenceConflict
from opsswarm.investigation.synthesis.abstention import InsufficientEvidence
from opsswarm.investigation.synthesis.policy import SynthesisEvidenceConflict
from opsswarm.investigation.tasks.evidence import EvidencePolicyVersion
from opsswarm.investigation.workflow_versions import (
    LIVE_DYNAMIC_INVESTIGATION_GRAPH_VERSION,
    InvestigationGraphVersion,
    WorkflowVersion,
)
from opsswarm.observability import extract_trace_context, mark_span_error
from opsswarm.worker.usage import ModelUsageTracker

logger = logging.getLogger(__name__)


class TerminalProcessorOutcome(StrictModel):
    """动态图只交出业务路由引用，不能伪装成固定根因成功。"""

    source_review_route_id: UUID | None
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    model_name: str = Field(min_length=1, max_length=200)
    unreviewed_round_id: UUID | None = None
    unreviewed_hypothesis_id: UUID | None = None
    synthesis_input_rejection: SynthesisInputRejection | None = None
    insufficient_evidence: InsufficientEvidence | None = None


class ProcessorContext(StrictModel):
    """Worker 交给处理器的持久路由上下文。"""

    request: InvestigationRequest
    mode: InvestigationMode
    data_source_mode: InvestigationDataSourceMode
    work_item_kind: WorkItemKind
    graph_thread_id: str | None
    workflow_version: WorkflowVersion
    graph_version: InvestigationGraphVersion | None = None
    coordination_policy: CoordinationPolicy | None = None
    investigation_run_id: UUID | None = None
    lease_token: UUID | None = None
    call_budget: CallBudgetPolicy | None = None
    model_budget: ModelBudgetPolicy | None = None
    context_policy_version: ContextPolicyVersion | None = None
    evidence_policy_version: EvidencePolicyVersion | None = None
    observation_cutoff_at: datetime | None = None


class InvestigationProcessor(Protocol):
    """隔离 LangChain、假模型和未来 LangGraph 处理器。"""

    async def process(self, context: ProcessorContext) -> TerminalProcessorOutcome:
        """调查一个事故并返回可持久化结果。"""


class InvestigationWorker:
    """通过租约运行一个任务，不在进程内维护队列状态。"""

    def __init__(
        self,
        *,
        store: InvestigationStore,
        processor: InvestigationProcessor,
        worker_id: str,
        clock: Callable[[], datetime],
        handoff_store: TerminalHandoffStore,
        lease_duration: timedelta = timedelta(minutes=6),
        processing_timeout: timedelta = timedelta(minutes=5),
        base_retry_delay: timedelta = timedelta(seconds=5),
        max_retry_delay: timedelta = timedelta(minutes=5),
        model_name: str | None = None,
        usage_tracker: ModelUsageTracker | None = None,
        tracer: Tracer | None = None,
    ) -> None:
        if base_retry_delay < timedelta(0):
            raise ValueError("base_retry_delay 不能小于 0")
        if max_retry_delay < base_retry_delay:
            raise ValueError("max_retry_delay 不能小于 base_retry_delay")
        if max_retry_delay > timedelta(hours=1):
            raise ValueError("max_retry_delay 不能超过 1 小时")
        if processing_timeout <= timedelta(0):
            raise ValueError("processing_timeout 必须大于 0")
        if processing_timeout >= lease_duration:
            raise ValueError("processing_timeout 必须小于 lease_duration")
        self._store = store
        self._processor = processor
        self._worker_id = worker_id
        self._clock = clock
        self._lease_duration = lease_duration
        self._processing_timeout = processing_timeout
        self._base_retry_delay = base_retry_delay
        self._max_retry_delay = max_retry_delay
        self._model_name = model_name
        self._usage_tracker = usage_tracker
        self._handoff_store = handoff_store
        self._tracer = tracer or trace.get_tracer(__name__)

    async def run_once(self) -> bool:
        """领取至多一个任务；无可用任务返回 False。"""

        claimed = await self._store.claim_next(
            worker_id=self._worker_id,
            occurred_at=self._clock(),
            lease_duration=self._lease_duration,
            data_source_mode=InvestigationDataSourceMode.LIVE,
            supported_workflow_versions=(WorkflowVersion.V3,),
            supported_dynamic_graph_versions=(LIVE_DYNAMIC_INVESTIGATION_GRAPH_VERSION,),
            model_name=self._model_name,
            model_pricing=(
                self._usage_tracker.pricing if self._usage_tracker is not None else None
            ),
        )
        if claimed is None:
            return False
        logger.info(
            "领取调查任务 work_item_id=%s run_id=%s mode=%s data_source_mode=%s attempt=%s",
            claimed.work_item.id,
            claimed.run.id,
            claimed.run.mode.value,
            claimed.run.data_source_mode.value,
            claimed.work_item.attempt_count,
        )
        lease_token = claimed.work_item.lease_token
        if lease_token is None:
            raise RuntimeError("已领取任务缺少 lease_token")
        if self._usage_tracker is not None:
            self._usage_tracker.begin_attempt()

        parent_context = extract_trace_context(claimed.work_item.trace_context)
        with self._tracer.start_as_current_span(
            "opsswarm.investigation.attempt",
            context=parent_context,
            kind=SpanKind.CONSUMER,
            attributes={
                "messaging.system": "postgresql",
                "messaging.operation.name": "process",
                "messaging.message.id": str(claimed.work_item.id),
                "opsswarm.investigation.run_id": str(claimed.run.id),
                "opsswarm.investigation.mode": claimed.run.mode.value,
                "opsswarm.investigation.data_source_mode": claimed.run.data_source_mode.value,
                "opsswarm.worker.attempt": claimed.work_item.attempt_count,
            },
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            try:
                outcome = await asyncio.wait_for(
                    self._processor.process(
                        ProcessorContext(
                            request=claimed.request,
                            mode=claimed.run.mode,
                            data_source_mode=claimed.run.data_source_mode,
                            work_item_kind=claimed.work_item.kind,
                            graph_thread_id=claimed.run.graph_thread_id,
                            workflow_version=claimed.run.workflow_version,
                            graph_version=claimed.run.graph_version,
                            coordination_policy=claimed.run.coordination_policy,
                            investigation_run_id=claimed.run.id,
                            lease_token=lease_token,
                            call_budget=claimed.run.call_budget,
                            model_budget=claimed.run.model_budget,
                            context_policy_version=claimed.run.context_policy_version,
                            evidence_policy_version=claimed.run.evidence_policy_version,
                            observation_cutoff_at=claimed.run.observation_cutoff_at,
                        )
                    ),
                    timeout=self._processing_timeout.total_seconds(),
                )
            except Exception as error:
                decision = classify_failure(error)
                if decision.propagate:
                    self._finish_usage()
                    raise
                usage = self._finish_usage()
                mark_span_error(span, error)
                occurred_at = self._clock()
                await self._store.fail(
                    claimed.work_item.id,
                    lease_token=lease_token,
                    occurred_at=occurred_at,
                    error=_safe_error(error, decision),
                    retry_delay=(
                        choose_retry_delay(
                            self._base_retry_delay,
                            self._max_retry_delay,
                            attempt_count=claimed.work_item.attempt_count,
                            jitter=random(),
                            observed_at=occurred_at,
                            hints=decision.retry_after,
                        )
                        if decision.retryable
                        else None
                    ),
                    retryable=decision.retryable,
                    usage=usage,
                )
                logger.warning(
                    "调查任务处理失败 work_item_id=%s run_id=%s error_code=%s",
                    claimed.work_item.id,
                    claimed.run.id,
                    type(error).__name__[:100],
                )
                return True

            usage = self._finish_usage()
            await self._handoff_store.handoff(
                claimed.work_item.id,
                lease_token=lease_token,
                source_review_route_id=outcome.source_review_route_id,
                source_sha256=outcome.source_sha256,
                model_name=outcome.model_name,
                usage=usage,
                clock=self._clock,
                unreviewed_round_id=outcome.unreviewed_round_id,
                unreviewed_hypothesis_id=outcome.unreviewed_hypothesis_id,
                synthesis_input_rejection=outcome.synthesis_input_rejection,
                insufficient_evidence=outcome.insufficient_evidence,
            )
            span.set_status(Status(StatusCode.OK))
            logger.info("调查终端已交接 work_item_id=%s", claimed.work_item.id)
        return True

    async def run_forever(
        self,
        *,
        poll_interval: timedelta,
        stop_event: asyncio.Event | None = None,
    ) -> None:
        """持续领取任务；停止后不再领取新任务，当前任务先完成结算。"""

        if not timedelta(milliseconds=100) <= poll_interval <= timedelta(minutes=1):
            raise ValueError("poll_interval 必须在 100 毫秒到 1 分钟之间")
        while stop_event is None or not stop_event.is_set():
            processed = await self.run_once()
            if processed:
                continue
            if stop_event is None:
                await asyncio.sleep(poll_interval.total_seconds())
                continue
            with suppress(TimeoutError):
                await asyncio.wait_for(
                    stop_event.wait(),
                    timeout=poll_interval.total_seconds(),
                )

    def _finish_usage(self) -> ModelUsageTelemetry:
        if self._usage_tracker is None:
            return ModelUsageTelemetry()
        return self._usage_tracker.finish_attempt()


def _safe_error(error: Exception, decision: FailureDecision | None = None) -> WorkItemError:
    """从分类和有界计数生成说明，避免异常消息携带密钥或模型输入。"""

    decision = decision or classify_failure(error)
    messages = {
        FailureCategory.TRANSIENT: "调查出现可恢复故障，重试受原预算和次数限制",
        FailureCategory.BUDGET: "调查预算或固定模型配置阻止继续执行，停止自动重试",
        FailureCategory.INVALID: "调查输入、权限、来源或契约错误，停止自动重试",
        FailureCategory.UNKNOWN: "调查出现未分类错误，停止自动重试",
        FailureCategory.OWNERSHIP: "调查执行者已失去所有权",
        FailureCategory.CONTROL: "调查控制信号继续传播",
    }
    message = messages[decision.category]
    if isinstance(error, RootInputBudgetExceeded):
        stage = "综合" if error.operation == CallOperation.SYNTHESIZE else "独立审查"
        detail = error.diagnostics
        largest_bytes = max(layer.input_bytes for layer in detail.layers)
        message = (
            f"第 {error.round_number} 轮{stage}在模型预留前超过单次输入预算。"
            f"最大占用层 {detail.largest_layer} 为 {largest_bytes} 字节，"
            f"输入共 {detail.input_bytes} 字节，"
            f"项目估算 {detail.estimated_input_tokens} Token，"
            f"上限 {detail.input_token_capacity} Token。"
        )
    elif isinstance(
        error, (ReviewOutputRejected, ReviewEvidenceConflict, SynthesisEvidenceConflict)
    ):
        message = str(error)
    return WorkItemError(error_code=decision.error_code, message=message)
