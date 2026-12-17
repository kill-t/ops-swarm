"""供独立审查使用的专业事实，由完整摘要和同轮证据确定性派生。"""

import re
from typing import Any

from opsswarm.investigation.working_summary.hashing import canonical_json_bytes

SUMMARY_FACTS_FIELD = "summary_facts_view"
METRIC_STATES_FIELD = "metric_sample_states"
SUMMARY_FACTS_HINT = (
    " 专业报告和读取回执保留原文。available_evidence_ids 是专业目录，"
    "read_evidence_ids 和 read_coverage 记录实际读取。report_submission 指向最终报告的成功提交。"
    "incomplete_calls 列出所有失败及未知调用，same_attempt_as_report 标记其是否属于报告所在尝试。"
    "结合成功提交判断最终状态。采样字段缺失表示未提供，显式 null 表示未知，只有实测 0 代表零；"
    "不得跨采样点填补。metric_sample_states 如存在，按证据及采样时间逐项区分这三种情况。"
    " rationale 用三句短话（合计不超过 300 字符），概括故障与反证、逐点采样和异常归属。"
    "其余待确认细节放入 evidence_gaps 或 competing_explanations。"
    "同一证据 ID 只能列在支持或反证的一个列表。证据包含不同方向的信息时，"
    "按当前假设决定引用类别，另一方向的事实写入理由。"
)
_MINUTE = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]Z")


def summary_facts(
    body: dict[str, Any], *, include_submission: bool = True, include_attempt: bool = True
) -> list[dict[str, Any]]:
    tasks = body["task_context"]["tasks"]
    if not isinstance(tasks, list) or any(not isinstance(task, dict) for task in tasks):
        raise ValueError("审查任务范围结构错误")
    assignments = {
        task["task_id"]: {key: value for key, value in task.items() if key != "task_id"}
        for task in tasks
    }
    if len(assignments) != len(tasks):
        raise ValueError("审查任务身份重复")
    projected = []
    for wrapped in body["working_summaries"]:
        summary = wrapped["summary"]
        calls = summary["calls"]
        if "call_fields" in summary:
            calls = [dict(zip(summary["call_fields"], row, strict=True)) for row in calls]
        failures = []
        for call in calls:
            if call["status"] != "succeeded":
                failure = {
                    key: call[key]
                    for key in ("sequence", "operation", "kind", "status", "error_code")
                }
                if include_attempt:
                    failure["same_attempt_as_report"] = call["attempt_id"] == summary["attempt_id"]
                failures.append(failure)
        facts = {
            "task_id": summary["task_id"],
            "report": summary["report"],
            "available_evidence_ids": [
                entry["evidence_id"] for entry in summary["evidence_catalog"]["entries"]
            ],
            "read_evidence_ids": summary["read_evidence_ids"],
            "incomplete_calls": failures,
        }
        if summary["assignment"] != assignments.get(summary["task_id"]):
            facts["assignment"] = summary["assignment"]
        if "read_coverage" in summary:
            facts["read_coverage"] = summary["read_coverage"]
        if include_submission:
            report_calls = [call for call in calls if call["call_id"] == summary["source_call_id"]]
            if len(report_calls) != 1 or (
                report_calls[0]["attempt_id"] != summary["attempt_id"]
                or report_calls[0]["kind"] != "model"
                or report_calls[0]["status"] != "succeeded"
            ):
                raise ValueError("最终报告缺少同一尝试的成功模型调用")
            facts["report_submission"] = {
                "status": "succeeded",
                "sequence": report_calls[0]["sequence"],
            }
        projected.append({"summary": facts})
    return projected


def metric_sample_states(
    observations: tuple[dict[str, Any], ...], *, field: str
) -> list[dict[str, Any]]:
    states = []
    for sample in observations:
        item = {"minute": sample["minute"], "field": field, "state": "missing"}
        if field in sample:
            value = sample[field]
            item["state"] = "explicit_null" if value is None else "recorded"
            item["value"] = value
        states.append(item)
    return states


def _authentication_samples(evidence: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(evidence, list) or any(not isinstance(item, dict) for item in evidence):
        raise ValueError("审查证据结构错误")
    field = "auth_rejections"
    states = []
    for item in evidence:
        if item["kind"] != "metric":
            continue
        attributes = item["attributes"]
        if not isinstance(attributes, dict):
            raise ValueError("指标证据属性结构错误")
        rows = attributes.get("observations")
        if not isinstance(rows, list) or not 1 <= len(rows) <= 60:
            continue
        if not all(
            isinstance(row, dict)
            and isinstance(row.get("minute"), str)
            and _MINUTE.fullmatch(row["minute"])
            and (row.get(field) is None or type(row[field]) is int and row[field] >= 0)
            for row in rows
        ):
            continue
        if len({row["minute"] for row in rows}) != len(rows) or not any(
            field in row for row in rows
        ):
            continue
        states.append(
            {
                "evidence_id": item["evidence_id"],
                "samples": metric_sample_states(tuple(rows), field=field),
            }
        )
    return states


def project_review_facts(body: dict[str, Any], *, version: str) -> dict[str, Any]:
    return body | {
        SUMMARY_FACTS_FIELD: version,
        "working_summaries": summary_facts(body),
        METRIC_STATES_FIELD: _authentication_samples(body["evidence"]),
    }


def restore_review_facts(
    body: dict[str, Any], summaries: list[dict[str, Any]], *, version: str
) -> dict[str, Any]:
    """重建后复算模型实际看到的表示，避免覆写原始请求。"""
    if body.get(SUMMARY_FACTS_FIELD) != version or "input_view" in body:
        raise ValueError("审查摘要事实与固定视图不一致")
    source = {
        key: value
        for key, value in body.items()
        if key not in (SUMMARY_FACTS_FIELD, METRIC_STATES_FIELD)
    }
    source["working_summaries"] = summaries
    canonical_view = canonical_json_bytes(project_review_facts(source, version=version))
    if canonical_view != canonical_json_bytes(body):
        raise ValueError("审查摘要事实与持久材料不一致")
    return source
