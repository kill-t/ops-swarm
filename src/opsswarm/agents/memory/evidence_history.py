"""为现场专业模型预览较早的长证据，保留完整工具配对及精确回读引用。"""

import hashlib
import json
from typing import Any, Final
from uuid import UUID

from opsswarm.investigation.budget.model_contracts import TextModelMessage
from opsswarm.investigation.context.evidence_contracts import ContextEvidenceDetail
from opsswarm.investigation.loop.contracts import AssistantMessage, ToolMessage
from opsswarm.investigation.loop.messages import READ_EVIDENCE_TOOL_NAME, validate_history
from opsswarm.investigation.working_summary.hashing import canonical_json_bytes

HISTORY_POLICY: Final = "evidence-history-preview-v1"
INPUT_VERSION: Final = "evidence-history-input-v1"
PROMPT_VERSION: Final = HISTORY_POLICY


def _preview(
    message: ToolMessage, view: dict[str, Any], original: bytes
) -> tuple[ToolMessage, str | None]:
    # 元信息与短属性沿用原始 JSON 值。独立的省略目录可区分真实属性中的同名标记。
    attributes = view["evidence"].get("attributes", {})
    visible = {}
    omitted = {}
    for key, value in attributes.items():
        value_bytes = canonical_json_bytes(value)
        if len(value_bytes) <= 256:
            visible[key] = value
        else:
            omitted[key] = {
                "omitted": True,
                "sha256": hashlib.sha256(value_bytes).hexdigest(),
                "bytes": len(value_bytes),
            }
    if not omitted:
        return message, None
    digest = hashlib.sha256(original).hexdigest()
    view["evidence"]["attributes"] = visible
    view.update(
        view_version=HISTORY_POLICY,
        incomplete=True,
        omitted_attributes=omitted,
        original_sha256=digest,
        original_bytes=len(original),
        reread={
            "tool": READ_EVIDENCE_TOOL_NAME,
            "arguments": {
                "evidence_id": view["evidence"]["evidence_id"],
                "snapshot_sha256": view["snapshot_sha256"],
            },
            "instruction": "需要省略属性时，使用这些参数重新读取完整证据。",
        },
    )
    encoded = canonical_json_bytes(view)
    if len(encoded) > 4096 or len(original) - len(encoded) < 256:
        return message, None
    return message.model_copy(
        update={"content": encoded.decode()}
    ), f"{message.tool_call_id}:{digest}"


def project_evidence_history(
    history: tuple[AssistantMessage | ToolMessage, ...],
    *,
    run_id: UUID,
    task_id: UUID,
    snapshot_sha256: str,
    evidence_ids: tuple[str, ...],
) -> tuple[tuple[AssistantMessage | ToolMessage, ...], tuple[str, ...]]:
    """只投影已读历史。最近一对及不满足净收益的正文完整送入模型。"""

    validate_history(
        (
            TextModelMessage(role="system", content=""),
            TextModelMessage(role="user", content=""),
            *history,
        )
    )
    projected: list[AssistantMessage | ToolMessage] = []
    trimming: list[str] = []
    for index in range(0, len(history), 2):
        request, response = history[index : index + 2]
        assert isinstance(request, AssistantMessage) and isinstance(response, ToolMessage)
        call = request.tool_calls[0]
        if call.name != READ_EVIDENCE_TOOL_NAME:
            raise ValueError("现场证据历史只接受已配对的证据读取")
        raw = json.loads(response.content)
        detail = ContextEvidenceDetail.model_validate(raw)
        # 回读按原始 JSON 参数授权，避免类型校验归一化后接受另一个原文引用。
        if (
            raw["investigation_run_id"] != str(run_id)
            or raw["task_id"] != str(task_id)
            or detail.version != "task-evidence-live-dynamic-mcp-v1"
            or raw["snapshot_sha256"] != snapshot_sha256
            or detail.evidence.evidence_id not in evidence_ids
            or call.args
            != {"evidence_id": detail.evidence.evidence_id, "snapshot_sha256": snapshot_sha256}
        ):
            raise ValueError("工具历史的证据归属或回读参数不匹配")
        original = response.content.encode("utf-8")
        if index + 2 < len(history) and len(original) > 2048:
            response, reference = _preview(response, raw, original)
            if reference is not None:
                trimming.append(reference)
        projected.extend((request, response))
    return tuple(projected), tuple(trimming)
