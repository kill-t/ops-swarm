"""对照已提交证据回执与原模型输入，观察回读增加了哪些覆盖。"""

from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from itertools import groupby
from typing import Literal
from uuid import UUID

from pydantic import Field

from opsswarm.investigation.budget.contracts import CallBudgetSnapshot, CallReservationRecord
from opsswarm.investigation.budget.policy import operation_role
from opsswarm.investigation.context.evidence_pages import (
    ContextEvidencePage,
    merge_read_ranges,
    parse_evidence_result,
)
from opsswarm.investigation.context.hashing import content_hash
from opsswarm.investigation.loop.contracts import (
    EvidenceToolRequest,
    LoopModelInput,
    LoopToolResult,
    PagedReadEvidenceArguments,
    ToolMessage,
)
from opsswarm.investigation.tasks.contracts import TaskAttemptStatus, TaskModel
from opsswarm.investigation.tasks.records import TaskAttemptRecord
from opsswarm.investigation.working_summary.hashing import canonical_json_bytes

ReadCoverage = Literal[
    "coverage_extended",
    "already_visible",
    "revisits_hidden_detail",
    "view_unverified",
    "unconfirmed",
]


class EvidenceReadObservation(TaskModel):
    read_call_id: UUID
    source_model_call_id: UUID | None
    task_attempt_id: UUID | None
    evidence_id: str | None
    offset: int | None
    coverage: ReadCoverage
    new_attribute_bytes: int | None


class VisibleRereadStreak(TaskModel):
    task_attempt_id: UUID
    read_call_ids: tuple[UUID, ...] = Field(min_length=2)


class TaskAttemptFailure(TaskModel):
    attempt_id: UUID
    error_code: str


class TaskFailureStreak(TaskModel):
    task_id: UUID
    failures: tuple[TaskAttemptFailure, ...] = Field(min_length=2)


class EvidenceReadProgress(TaskModel):
    investigation_run_id: UUID
    reads: tuple[EvidenceReadObservation, ...]
    visible_reread_streaks: tuple[VisibleRereadStreak, ...]
    task_failure_streaks: tuple[TaskFailureStreak, ...]
    model_reservations: int
    provider_usage_count: int
    provider_peak_input_tokens: int | None
    estimated_peak_input_tokens: int | None


@dataclass(frozen=True, slots=True)
class _Receipt:
    message: ToolMessage
    interval: tuple[int, int]
    attributes_sha256: str
    total_bytes: int


def _receipt(call: CallReservationRecord, request: EvidenceToolRequest, result: object) -> _Receipt:
    message = LoopToolResult.model_validate(result).message
    arguments = request.arguments
    paged = isinstance(arguments, PagedReadEvidenceArguments)
    offset = arguments.offset if isinstance(arguments, PagedReadEvidenceArguments) else 0
    name = "read_evidence_page" if paged else "read_evidence"
    detail = parse_evidence_result(message.content)
    if (
        message.tool_call_id != request.tool_call_id
        or message.name != name
        or detail.investigation_run_id != call.investigation_run_id
        or detail.call_id != request.source_call_id
        or detail.task_id != call.task_id
        or detail.evidence.evidence_id != arguments.evidence_id
        or detail.snapshot_sha256 != arguments.snapshot_sha256
    ):
        raise ValueError("工具回执与读取身份不一致")
    if isinstance(detail, ContextEvidencePage):
        page = detail.page
        if not paged or page.offset != offset:
            raise ValueError("工具回执与读取位置不一致")
        end = page.next_offset if page.next_offset is not None else page.total_bytes
        return _Receipt(message, (page.offset, end), page.attributes_sha256, page.total_bytes)
    if offset != 0:
        raise ValueError("完整证据不对应非零页位置")
    attributes = canonical_json_bytes(detail.evidence.attributes)
    return _Receipt(message, (0, len(attributes)), sha256(attributes).hexdigest(), len(attributes))


def _uncovered(interval: tuple[int, int], receipts: list[_Receipt]) -> int:
    start, end = interval
    covered = sum(
        max(0, min(end, right) - max(start, left))
        for left, right in merge_read_ranges([receipt.interval for receipt in receipts])
    )
    return end - start - covered


def _visible_reread_streaks(
    reads: list[EvidenceReadObservation],
) -> tuple[VisibleRereadStreak, ...]:
    by_attempt: dict[UUID, list[EvidenceReadObservation]] = defaultdict(list)
    for read in reads:
        if read.task_attempt_id is not None:
            by_attempt[read.task_attempt_id].append(read)
    streaks = []
    for attempt_id, observations in by_attempt.items():
        for visible, group in groupby(observations, key=lambda r: r.coverage == "already_visible"):
            if visible:
                call_ids = tuple(read.read_call_id for read in group)
                if len(call_ids) >= 2:
                    streaks.append(
                        VisibleRereadStreak(task_attempt_id=attempt_id, read_call_ids=call_ids)
                    )
    return tuple(streaks)


def _task_failure_streaks(attempts: tuple[TaskAttemptRecord, ...]) -> tuple[TaskFailureStreak, ...]:
    def failure_group(item: tuple[int, TaskAttemptRecord]) -> int | None:
        index, attempt = item
        if (
            attempt.status is TaskAttemptStatus.FAILED
            and attempt.outcome is not None
            and attempt.outcome.error_code is not None
        ):
            # 连续失败的实际序号和遍历下标同步递增，序号断档会另起一组。
            return attempt.attempt_number - index
        return None

    streaks = []
    ordered = sorted(attempts, key=lambda attempt: (attempt.task_id, attempt.attempt_number))
    for task_id, records in groupby(ordered, key=lambda attempt: attempt.task_id):
        for key, group in groupby(enumerate(records), key=failure_group):
            if key is None:
                continue
            failures = []
            for _, attempt in group:
                assert attempt.outcome is not None and attempt.outcome.error_code is not None
                failures.append(
                    TaskAttemptFailure(attempt_id=attempt.id, error_code=attempt.outcome.error_code)
                )
            if len(failures) >= 2:
                streaks.append(TaskFailureStreak(task_id=task_id, failures=tuple(failures)))
    return tuple(streaks)


def diagnose_read_progress(
    snapshot: CallBudgetSnapshot,
    interactions: dict[UUID, tuple[EvidenceToolRequest | None, object]],
    source_inputs: dict[UUID, object],
    task_attempts: tuple[TaskAttemptRecord, ...],
) -> EvidenceReadProgress:
    calls = {call.id: call for call in snapshot.calls}
    receipts: dict[tuple[UUID, str, str, str, int], list[_Receipt]] = defaultdict(list)
    observations: list[EvidenceReadObservation] = []
    for call in snapshot.calls:
        if call.id not in interactions:
            continue
        request, result = interactions[call.id]
        coverage: ReadCoverage = "unconfirmed"
        added = None
        source = calls.get(request.source_call_id) if request else None
        if (
            request is not None
            and call.kind == "tool"
            and call.status == "succeeded"
            and call.task_attempt_id is not None
            and source is not None
            and source.kind == "model"
            and source.status == "succeeded"
            and source.sequence < call.sequence
            and source.investigation_attempt_id == call.investigation_attempt_id
            and source.task_attempt_id == call.task_attempt_id
            and source.task_id == call.task_id
            and operation_role(source.operation) == operation_role(call.operation)
            and source.invocation_index == call.invocation_index
        ):
            try:
                receipt = _receipt(call, request, result)
            except ValueError:
                pass
            else:
                # 只合并同一尝试、同一不可变属性正文的回执。
                earlier = receipts[
                    (
                        call.task_attempt_id,
                        request.arguments.evidence_id,
                        request.arguments.snapshot_sha256,
                        receipt.attributes_sha256,
                        receipt.total_bytes,
                    )
                ]
                added = _uncovered(receipt.interval, earlier)
                coverage = (
                    "coverage_extended"
                    if added
                    else _repeat_coverage(receipt, earlier, source, source_inputs.get(source.id))
                )
                earlier.append(receipt)
        arguments = request.arguments if request else None
        observations.append(
            EvidenceReadObservation(
                read_call_id=call.id,
                source_model_call_id=request.source_call_id if request else None,
                task_attempt_id=call.task_attempt_id,
                evidence_id=arguments.evidence_id if arguments else None,
                offset=(
                    arguments.offset if isinstance(arguments, PagedReadEvidenceArguments) else 0
                )
                if arguments
                else None,
                coverage=coverage,
                new_attribute_bytes=added,
            )
        )
    models = [call for call in snapshot.calls if call.kind == "model"]
    reported = [call.model_usage.input_tokens for call in models if call.model_usage is not None]
    estimated = [
        call.model_allocation.estimated_input_tokens
        for call in models
        if call.model_allocation is not None
    ]
    return EvidenceReadProgress(
        investigation_run_id=snapshot.investigation_run_id,
        reads=tuple(observations),
        visible_reread_streaks=_visible_reread_streaks(observations),
        task_failure_streaks=_task_failure_streaks(task_attempts),
        model_reservations=len(models),
        provider_usage_count=len(reported),
        provider_peak_input_tokens=max(reported, default=None),
        estimated_peak_input_tokens=max(estimated, default=None),
    )


def _repeat_coverage(
    current: _Receipt, earlier: list[_Receipt], source: CallReservationRecord, raw_input: object
) -> ReadCoverage:
    try:
        inputs = LoopModelInput.model_validate(raw_input)
        if source.model_allocation is None or source.model_allocation.input_sha256 != content_hash(
            inputs
        ):
            return "view_unverified"
    except ValueError:
        return "view_unverified"
    # 仅将原样保留的工具回执视为可见，预览和引用不会冒充完整正文。
    visible = [receipt for receipt in earlier if receipt.message in inputs.messages]
    return "revisits_hidden_detail" if _uncovered(current.interval, visible) else "already_visible"
