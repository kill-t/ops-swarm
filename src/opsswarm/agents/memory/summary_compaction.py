"""压缩工作摘要的重复包装与调用列名，保留可逆的完整内容。"""

import hashlib
from copy import deepcopy
from typing import Any

from opsswarm.investigation.working_summary.hashing import canonical_json_bytes

COMPACT_SUMMARY_VERSION = "working-summary-compact-v1"
CALL_FIELDS = (
    "call_id",
    "attempt_id",
    "sequence",
    "invocation_index",
    "kind",
    "operation",
    "status",
    "error_code",
)
_IDENTITY_FIELDS = ("task_id", "investigation_run_id", "attempt_id", "version")
_SUMMARY_FIELDS = {
    *_IDENTITY_FIELDS,
    "assignment",
    "report",
    "result_sha256",
    "source_call_id",
    "source_result_sha256",
    "evidence_catalog",
    "read_evidence_ids",
    "calls",
}


def _require_structure(value: dict[str, Any], run_id: str) -> None:
    # 原业务链校验事实；此处只校验无损变换的结构、原文身份与归属，不重新解释字段。
    if not isinstance(value, dict) or set(value) != {
        *_IDENTITY_FIELDS,
        "summary",
        "content_sha256",
        "created_at",
    }:
        raise ValueError("工作摘要外层字段不完整")
    summary = value["summary"]
    version = value.get("version")
    summary_fields = _SUMMARY_FIELDS
    if version == "task-working-summary-page-v2":
        summary_fields = _SUMMARY_FIELDS | {"read_coverage"}
    if not isinstance(summary, dict) or set(summary) != summary_fields:
        raise ValueError("工作摘要结构不受支持")
    if (
        version not in ("task-working-summary-v1", "task-working-summary-page-v2")
        or value["investigation_run_id"] != run_id
        or any(
            canonical_json_bytes(value[field]) != canonical_json_bytes(summary[field])
            for field in _IDENTITY_FIELDS
        )
        or hashlib.sha256(canonical_json_bytes(summary)).hexdigest() != value["content_sha256"]
    ):
        raise ValueError("工作摘要原文散列或运行身份不匹配")
    calls = summary["calls"]
    if (
        not isinstance(calls, list)
        or not 1 <= len(calls) <= 160
        or any(not isinstance(call, dict) or set(call) != set(CALL_FIELDS) for call in calls)
    ):
        raise ValueError("工作摘要调用结构不完整")


def compact_summary(value: dict[str, Any], *, run_id: str) -> dict[str, Any]:
    """压缩已由来源链验证的摘要，不归一化或丢弃原始 JSON 值。"""

    _require_structure(value, run_id)
    summary = deepcopy(value["summary"])
    calls = summary["calls"]
    summary["call_fields"] = list(CALL_FIELDS)
    summary["calls"] = [[call[field] for field in CALL_FIELDS] for call in calls]
    return {
        "view_version": COMPACT_SUMMARY_VERSION,
        "content_sha256": value["content_sha256"],
        "created_at": value["created_at"],
        "summary": summary,
    }


def restore_summary(value: dict[str, Any], *, run_id: str) -> dict[str, Any]:
    """用于可逆性核验；压缩视图本身不成为新的工作摘要事实。"""

    if set(value) != {"view_version", "content_sha256", "created_at", "summary"} or (
        value["view_version"] != COMPACT_SUMMARY_VERSION
    ):
        raise ValueError("压缩摘要版本或字段不受支持")
    summary = deepcopy(value["summary"])
    if summary.pop("call_fields") != list(CALL_FIELDS):
        raise ValueError("压缩摘要调用列不匹配")
    rows = summary["calls"]
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != len(CALL_FIELDS) for row in rows
    ):
        raise ValueError("压缩摘要调用行不完整")
    summary["calls"] = [dict(zip(CALL_FIELDS, row, strict=True)) for row in rows]
    full = {
        **{field: summary[field] for field in _IDENTITY_FIELDS},
        "summary": summary,
        "content_sha256": value["content_sha256"],
        "created_at": value["created_at"],
    }
    _require_structure(full, run_id)
    return full
