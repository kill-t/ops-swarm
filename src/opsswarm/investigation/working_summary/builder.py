"""将已验证的专业输出投影为工作摘要，不增加事实或自然语言分类。"""

import hashlib

from opsswarm.investigation.budget.contracts import CallReservationRecord
from opsswarm.investigation.context.catalog import catalog_group
from opsswarm.investigation.context.evidence_contracts import ContextEvidenceDetail
from opsswarm.investigation.context.evidence_pages import (
    PAGE_READ_POLICY,
    ContextEvidencePage,
    merge_read_ranges,
    parse_evidence_result,
    render_evidence,
)
from opsswarm.investigation.loop.contracts import (
    AssistantMessage,
    LoopModelResult,
    PagedReadEvidenceArguments,
    ReadEvidenceArguments,
    ToolMessage,
)
from opsswarm.investigation.loop.policy import validate_model_result
from opsswarm.investigation.models import SpecialistReport
from opsswarm.investigation.tasks.contracts import TaskAssignment
from opsswarm.investigation.tasks.errors import TaskFactConflict
from opsswarm.investigation.tasks.evidence import TaskEvidenceRecord, require_matching_assignment
from opsswarm.investigation.tasks.results import TaskResultRecord
from opsswarm.investigation.working_summary.contracts import (
    PAGE_SUMMARY_VERSION,
    SUMMARY_VERSION,
    EvidenceReadCoverage,
    SummaryCallReference,
    TaskWorkingSummary,
)
from opsswarm.investigation.working_summary.hashing import canonical_json_bytes, material_hash


def build_summary(
    result: TaskResultRecord,
    evidence: TaskEvidenceRecord,
    assignment: TaskAssignment,
    calls: tuple[CallReservationRecord, ...],
    final: CallReservationRecord,
    output: LoopModelResult,
    history: tuple[AssistantMessage | ToolMessage, ...],
    *,
    read_policy: str | None = None,
) -> TaskWorkingSummary:
    if read_policy not in (None, PAGE_READ_POLICY):
        raise TaskFactConflict("working_summary_policy_invalid", "不支持的证据读取策略")
    paging = read_policy == PAGE_READ_POLICY
    calls = tuple(sorted(calls, key=lambda c: c.sequence))
    require_matching_assignment(evidence.snapshot, assignment)
    if (
        evidence.task_id != result.task_id
        or evidence.investigation_run_id != result.investigation_run_id
        or result.result.evidence != evidence.snapshot.evidence
        or result.result.evidence_snapshot_id != evidence.snapshot.evidence_snapshot_id
        or result.result.data_source_mode != evidence.snapshot.data_source_mode
        or final.task_attempt_id != result.attempt_id
        or final.status != "succeeded"
        or final.kind != "model"
        or final.operation.value != f"analyze_{assignment.role.value}"
        or not calls
        or final.id not in {c.id for c in calls}
        or any(
            c.task_id != result.task_id
            or c.investigation_run_id != result.investigation_run_id
            or c.status == "reserved"
            for c in calls
        )
    ):
        raise TaskFactConflict("working_summary_source_invalid", "摘要来源不完整或不属于当前任务")
    # 历史只包含已完成的配对，未完成交互不能被摘要掩盖。
    if len(history) % 2:
        raise TaskFactConflict("working_summary_source_invalid", "摘要不能拆分工具消息配对")
    read_model_ids = [
        c.id
        for c in sorted(calls, key=lambda c: c.invocation_index)
        if c.kind == "model"
        and c.task_attempt_id == result.attempt_id
        and c.status == "succeeded"
        and c.invocation_index < final.invocation_index
    ]
    if len(read_model_ids) != len(history) // 2:
        raise TaskFactConflict("working_summary_source_invalid", "摘要缺少成功读取的模型来源")
    validate_model_result(output, assignment.role.value, history, allow_paging=paging)
    message = output.messages[0]
    assert isinstance(message, AssistantMessage)
    if (
        message.tool_calls[0].name != "SpecialistReport"
        or SpecialistReport.model_validate(message.tool_calls[0].args) != result.result.report
    ):
        raise TaskFactConflict("working_summary_report_mismatch", "最终模型交互与专业结果不一致")
    read_ids = set()
    coverage_ranges: dict[str, list[tuple[int, int]]] = {}
    coverage_attributes: dict[str, bytes] = {}
    for index in range(0, len(history), 2):
        request, item = history[index : index + 2]
        if (
            not isinstance(request, AssistantMessage)
            or len(request.tool_calls) != 1
            or not isinstance(item, ToolMessage)
            or request.tool_calls[0].name
            not in (("read_evidence", "read_evidence_page") if paging else ("read_evidence",))
            or item.name != request.tool_calls[0].name
            or item.tool_call_id != request.tool_calls[0].id
        ):
            raise TaskFactConflict("working_summary_source_invalid", "摘要来源消息配对不完整")
        if isinstance(item, ToolMessage):
            detail = (
                parse_evidence_result(item.content)
                if paging
                else ContextEvidenceDetail.model_validate_json(item.content)
            )
            expected = next(
                (
                    e
                    for e in evidence.snapshot.evidence
                    if e.evidence_id == detail.evidence.evidence_id
                ),
                None,
            )
            if expected is None:
                raise TaskFactConflict("working_summary_source_invalid", "已读证据不属于任务快照")
            arguments = (
                PagedReadEvidenceArguments.model_validate(request.tool_calls[0].args)
                if request.tool_calls[0].name == "read_evidence_page"
                else ReadEvidenceArguments.model_validate(request.tool_calls[0].args)
            )
            expected_detail = ContextEvidenceDetail(
                investigation_run_id=result.investigation_run_id,
                call_id=detail.call_id,
                task_id=result.task_id,
                version=evidence.snapshot.version,
                snapshot_id=evidence.snapshot.evidence_snapshot_id,
                snapshot_sha256=evidence.content_sha256,
                evidence=expected,
            )
            expected_response: ContextEvidenceDetail | ContextEvidencePage = expected_detail
            if paging:
                expected_response = render_evidence(
                    expected_detail,
                    arguments.offset if isinstance(arguments, PagedReadEvidenceArguments) else 0,
                )
                if request.tool_calls[0].name == "read_evidence" and isinstance(
                    expected_response, ContextEvidencePage
                ):
                    raise TaskFactConflict(
                        "working_summary_source_invalid", "长证据不能绕过分页读取"
                    )
            response_matches = (
                canonical_json_bytes(detail.model_dump(mode="json"))
                == canonical_json_bytes(expected_response.model_dump(mode="json"))
                if paging
                else detail == expected_detail
            )
            if (
                detail.investigation_run_id != result.investigation_run_id
                or detail.task_id != result.task_id
                or detail.snapshot_sha256 != evidence.content_sha256
                or detail.snapshot_id != evidence.snapshot.evidence_snapshot_id
                or detail.version != evidence.snapshot.version
                or not response_matches
                or arguments.evidence_id != detail.evidence.evidence_id
                or arguments.snapshot_sha256 != evidence.content_sha256
                or request.tool_calls[0].args != arguments.model_dump(mode="json")
                or detail.call_id != read_model_ids[index // 2]
            ):
                raise TaskFactConflict("working_summary_source_invalid", "已读材料与快照不一致")
            read_ids.add(detail.evidence.evidence_id)
            if paging:
                attributes = canonical_json_bytes(expected.attributes)
                coverage_attributes[expected.evidence_id] = attributes
                start, end = 0, len(attributes)
                if isinstance(detail, ContextEvidencePage):
                    start = detail.page.offset
                    end = (
                        detail.page.next_offset
                        if detail.page.next_offset is not None
                        else detail.page.total_bytes
                    )
                coverage_ranges.setdefault(expected.evidence_id, []).append((start, end))
    read_coverage = None
    if paging:
        coverage: list[EvidenceReadCoverage] = []
        for evidence_id in sorted(read_ids):
            attributes = coverage_attributes[evidence_id]
            ranges = merge_read_ranges(coverage_ranges[evidence_id])
            coverage.append(
                EvidenceReadCoverage(
                    evidence_id=evidence_id,
                    attributes_sha256=hashlib.sha256(attributes).hexdigest(),
                    total_bytes=len(attributes),
                    ranges=ranges,
                    complete=ranges == ((0, len(attributes)),),
                )
            )
        read_coverage = tuple(coverage)
    return TaskWorkingSummary(
        version=PAGE_SUMMARY_VERSION if paging else SUMMARY_VERSION,
        investigation_run_id=result.investigation_run_id,
        task_id=result.task_id,
        attempt_id=result.attempt_id,
        assignment=assignment,
        report=result.result.report,
        result_sha256=material_hash(result.result),
        source_call_id=final.id,
        source_result_sha256=material_hash(output),
        evidence_catalog=catalog_group(evidence),
        read_evidence_ids=tuple(sorted(read_ids)),
        calls=tuple(
            SummaryCallReference.model_validate(
                {
                    "call_id": c.id,
                    "attempt_id": c.task_attempt_id,
                    "operation": c.operation.value,
                    "sequence": c.sequence,
                    "invocation_index": c.invocation_index,
                    "kind": c.kind,
                    "status": c.status,
                    "error_code": c.error_code,
                }
            )
            for c in calls
        ),
        read_coverage=read_coverage,
    )
