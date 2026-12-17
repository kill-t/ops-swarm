"""工作摘要进入综合和独立审查时的范围校验与材料引用。"""

from collections.abc import Sequence
from uuid import UUID

from opsswarm.investigation.context.catalog import catalog_group
from opsswarm.investigation.context.contracts import ContextMaterial, ContextTaskMaterial
from opsswarm.investigation.context.hashing import content_hash
from opsswarm.investigation.tasks.errors import TaskFactConflict
from opsswarm.investigation.working_summary.contracts import WorkingSummaryRecord

WORKING_SUMMARIES_FIELD = "working_summaries"


def read_working_summaries(
    tasks: Sequence[ContextTaskMaterial],
    *,
    run_id: UUID,
    mismatch_message: str,
) -> tuple[WorkingSummaryRecord, ...]:
    """按调用给定的任务次序复核摘要，原始调用由持久层核验。"""
    summaries = []
    try:
        for task in tasks:
            if task.working_summary is None or task.result is None:
                raise ValueError("缺少工作摘要或结果")
            record = WorkingSummaryRecord.model_validate(
                task.working_summary.model_dump(mode="json")
            )
            summary = record.summary
            if (
                record.task_id != task.task_id
                or record.investigation_run_id != run_id
                or record.attempt_id != task.result.attempt_id
                or summary.assignment != task.assignment
                or summary.report != task.result.result.report
                or summary.result_sha256 != content_hash(task.result.result)
                or task.evidence.content_sha256 != content_hash(task.evidence.snapshot)
                or summary.evidence_catalog != catalog_group(task.evidence)
            ):
                raise ValueError("摘要不匹配当前业务材料")
            summaries.append(record)
    except ValueError:
        raise TaskFactConflict("context_summary_mismatch", mismatch_message) from None
    return tuple(summaries)


def restore_reports_from_working_summaries(
    payload: dict[str, object], summaries: tuple[WorkingSummaryRecord, ...]
) -> bool:
    """复核已组装的摘要，再原地还原报告供通用上下文校验。"""
    if WORKING_SUMMARIES_FIELD not in payload:
        return False
    supplied = payload[WORKING_SUMMARIES_FIELD]
    if "reports" in payload or not isinstance(supplied, list):
        raise ValueError("摘要与独立报告不能同时传入")
    actual = tuple(WorkingSummaryRecord.model_validate(value) for value in supplied)
    if actual != summaries:
        raise ValueError("已组装摘要与持久材料不符")
    del payload[WORKING_SUMMARIES_FIELD]
    payload["reports"] = [record.summary.report.model_dump(mode="json") for record in summaries]
    return True


def working_summary_materials(
    materials: Sequence[ContextMaterial], summaries: tuple[WorkingSummaryRecord, ...]
) -> tuple[ContextMaterial, ...]:
    """在原顺序中替换报告引用，保留实际使用的摘要版本及已读证据。"""
    references = {
        record.task_id: ContextMaterial(
            kind="task_working_summary",
            material_id=record.task_id,
            version=record.version,
            content_sha256=record.content_sha256,
            evidence_ids=record.summary.read_evidence_ids,
        )
        for record in summaries
    }
    return tuple(
        references[material.material_id] if material.kind == "task_result" else material
        for material in materials
    )
