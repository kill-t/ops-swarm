"""在旧预览上引用已完整保留的相同正文，保持原交互和审计身份。"""

import hashlib
import json
from dataclasses import dataclass
from typing import Final, Literal, TypedDict
from uuid import UUID

from opsswarm.agents.memory.evidence_history import (
    HISTORY_POLICY,
    INPUT_VERSION,
    project_evidence_history,
)
from opsswarm.investigation.budget.model_contracts import TextModelMessage
from opsswarm.investigation.loop.contracts import AssistantMessage, ToolMessage
from opsswarm.investigation.loop.prompts import (
    DEDUP_PROMPT,
    HISTORY_PROMPT,
    PREVIEW_GAIN_POLICY,
    PROMPT,
    PreviewGainPolicy,
)
from opsswarm.investigation.working_summary.hashing import canonical_json_bytes

DEDUP_POLICY: Final = "evidence-history-dedup-v2"
DEDUP_INPUT_VERSION: Final = "evidence-history-input-v2"
HistoryPolicy = Literal["evidence-history-preview-v1", "evidence-history-dedup-v2"]
HISTORY_POLICIES: Final = (HISTORY_POLICY, DEDUP_POLICY)
HISTORY_INPUT_VERSIONS: Final = (INPUT_VERSION, DEDUP_INPUT_VERSION)
_MINIMUM_SAVING_BYTES = 256


class EvidenceHistoryScope(TypedDict):
    run_id: UUID
    task_id: UUID
    snapshot_sha256: str
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True)
class HistoryProjection:
    messages: tuple[AssistantMessage | ToolMessage, ...]
    trimming: tuple[str, ...]
    prompt: str
    preview_gain_policy: PreviewGainPolicy | None = None


def _size(projection: HistoryProjection) -> int:
    # 用户材料和 Schema 均不变；比较完整消息编码，计入提示、转义及封装开销。
    messages = (TextModelMessage(role="system", content=projection.prompt), *projection.messages)
    return len(canonical_json_bytes([message.model_dump(mode="json") for message in messages]))


def project_history(
    history: tuple[AssistantMessage | ToolMessage, ...],
    *,
    policy: str,
    run_id: UUID,
    task_id: UUID,
    snapshot_sha256: str,
    evidence_ids: tuple[str, ...],
    guard_preview_gain: bool = False,
) -> HistoryProjection:
    if policy not in HISTORY_POLICIES:
        raise ValueError("不支持的专业历史策略")
    projected, trimming = project_evidence_history(
        history,
        run_id=run_id,
        task_id=task_id,
        snapshot_sha256=snapshot_sha256,
        evidence_ids=evidence_ids,
    )
    baseline = HistoryProjection(projected, trimming, HISTORY_PROMPT if trimming else PROMPT)
    if policy == HISTORY_POLICY:
        return baseline
    if guard_preview_gain and trimming:
        full = HistoryProjection(history, (), PROMPT)
        if _size(full) - _size(baseline) < _MINIMUM_SAVING_BYTES:
            baseline = HistoryProjection(history, (), PROMPT, PREVIEW_GAIN_POLICY)
    return deduplicate_history(history, baseline, snapshot_sha256=snapshot_sha256)


def deduplicate_history(
    history: tuple[AssistantMessage | ToolMessage, ...],
    baseline: HistoryProjection,
    *,
    snapshot_sha256: str,
    reference_prompt: str = DEDUP_PROMPT,
    reference_version: str = DEDUP_POLICY,
) -> HistoryProjection:
    """复用相同的引用和收益判定；调用方须先验证原始交互范围。"""

    projected, trimming = baseline.messages, baseline.trimming
    bodies: dict[tuple[str, int], set[bytes]] = {}
    groups: dict[int, tuple[str, int]] = {}
    keys: dict[int, tuple[str, bytes]] = {}
    anchors: dict[tuple[str, bytes], int] = {}
    for index in range(1, len(history), 2):
        original, visible = history[index], projected[index]
        assert isinstance(original, ToolMessage) and isinstance(visible, ToolMessage)
        raw = json.loads(original.content)
        evidence_id = raw["evidence"]["evidence_id"]
        # JSON 数字、布尔值和原始时间字符串的差异不能被 Python 相等规则抹掉。
        stable = canonical_json_bytes(
            {key: value for key, value in raw.items() if key != "call_id"}
        )
        key = (evidence_id, stable)
        offset = raw["page"]["offset"] if raw.get("view_version") == "evidence-page-v1" else 0
        group = (evidence_id, offset)
        bodies.setdefault(group, set()).add(stable)
        groups[index] = group
        keys[index] = key
        if original.content == visible.content:
            anchors[key] = index
    result = list(projected)
    references: dict[int, str] = {}
    for index, key in keys.items():
        target = anchors.get(key)
        if len(bodies[groups[index]]) != 1 or target is None or target <= index:
            continue
        original, anchor = history[index], history[target]
        assert isinstance(original, ToolMessage) and isinstance(anchor, ToolMessage)
        digest = hashlib.sha256(original.content.encode("utf-8")).hexdigest()
        anchor_digest = hashlib.sha256(anchor.content.encode("utf-8")).hexdigest()
        view = {
            "view_version": reference_version,
            "duplicate": True,
            "evidence_id": key[0],
            "snapshot_sha256": snapshot_sha256,
            "original_sha256": digest,
            "same_as_tool_call_id": anchor.tool_call_id,
            "same_as_original_sha256": anchor_digest,
        }
        if reference_version != DEDUP_POLICY:
            view["page_offset"] = groups[index][1]
        encoded = canonical_json_bytes(view).decode("utf-8")
        visible = projected[index]
        assert isinstance(visible, ToolMessage)
        if len(encoded.encode("utf-8")) >= len(visible.content.encode("utf-8")):
            continue
        result[index] = original.model_copy(update={"content": encoded})
        references[index] = (
            f"duplicate:{original.tool_call_id}:{digest}:{anchor.tool_call_id}:{anchor_digest}"
        )
    if not references:
        return baseline
    remaining = set(trimming)
    audit: list[str] = []
    for index in range(1, len(history), 2):
        original = history[index]
        assert isinstance(original, ToolMessage)
        preview = (
            f"{original.tool_call_id}:"
            f"{hashlib.sha256(original.content.encode('utf-8')).hexdigest()}"
        )
        if index in references:
            audit.append(references[index])
        elif preview in remaining:
            audit.append(preview)
    candidate = HistoryProjection(
        tuple(result), tuple(audit), reference_prompt, baseline.preview_gain_policy
    )
    return candidate if _size(baseline) - _size(candidate) >= _MINIMUM_SAVING_BYTES else baseline
