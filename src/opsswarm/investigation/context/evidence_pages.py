"""从不可变原证据生成有界属性页，不修改事实或猜测未读内容。"""

import hashlib
import json
from typing import Final, Literal, Self
from uuid import UUID

from pydantic import ConfigDict, Field, model_validator

from opsswarm.investigation.context.evidence_contracts import (
    ContextEvidenceDetail,
    EvidenceCatalogEntry,
    SnapshotHash,
)
from opsswarm.investigation.tasks.contracts import TaskModel
from opsswarm.investigation.tasks.errors import TaskFactConflict
from opsswarm.investigation.tasks.evidence import EvidencePolicyVersion
from opsswarm.investigation.working_summary.hashing import canonical_json_bytes

PAGE_READ_POLICY: Final = "evidence-page-v1"
PAGE_CONTEXT_VERSION: Final = "evidence-page-context-v1"
PAGE_INPUT_VERSION: Final = "evidence-page-input-v1"
PAGE_BYTES: Final = 4096


class EvidencePageChunk(TaskModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=False)
    offset: int = Field(ge=0, le=16384, strict=True)
    next_offset: int | None = Field(ge=1, le=16384, strict=True)
    total_bytes: int = Field(ge=1, le=16384, strict=True)
    attributes_sha256: SnapshotHash
    content: str = Field(max_length=4096)

    @model_validator(mode="after")
    def validate_range(self) -> Self:
        size = len(self.content.encode("utf-8"))
        end = self.offset + size
        if (
            not 0 < size <= PAGE_BYTES
            or not self.offset < end <= self.total_bytes
            or self.next_offset != (end if end < self.total_bytes else None)
        ):
            raise ValueError("属性页字节范围或续读位置不一致")
        return self


class ContextEvidencePage(TaskModel):
    view_version: Literal["evidence-page-v1"] = "evidence-page-v1"
    investigation_run_id: UUID
    call_id: UUID
    task_id: UUID
    version: EvidencePolicyVersion
    snapshot_id: str
    snapshot_sha256: SnapshotHash
    evidence: EvidenceCatalogEntry
    page: EvidencePageChunk


def render_evidence(
    detail: ContextEvidenceDetail, offset: int
) -> ContextEvidenceDetail | ContextEvidencePage:
    raw = canonical_json_bytes(detail.evidence.attributes)
    if type(offset) is not int or not 0 <= offset < len(raw):
        raise TaskFactConflict("evidence_page_invalid_offset", "属性页位置不在当前证据范围内")
    if len(raw) <= PAGE_BYTES:
        if offset != 0:
            raise TaskFactConflict("evidence_page_invalid_offset", "完整短证据没有后续属性页")
        return detail
    if raw[offset] & 0xC0 == 0x80:
        raise TaskFactConflict("evidence_page_invalid_offset", "属性页位置不是 UTF-8 字符边界")
    end = min(offset + PAGE_BYTES, len(raw))
    while end < len(raw) and raw[end] & 0xC0 == 0x80:
        end -= 1
    return ContextEvidencePage(
        **detail.model_dump(exclude={"evidence"}),
        evidence=EvidenceCatalogEntry.model_validate(
            detail.evidence.model_dump(exclude={"attributes"})
        ),
        page=EvidencePageChunk(
            offset=offset,
            next_offset=end if end < len(raw) else None,
            total_bytes=len(raw),
            attributes_sha256=hashlib.sha256(raw).hexdigest(),
            content=raw[offset:end].decode("utf-8"),
        ),
    )


def parse_evidence_result(content: str) -> ContextEvidenceDetail | ContextEvidencePage:
    supplied = json.loads(content)
    if isinstance(supplied, dict) and supplied.get("view_version") == PAGE_READ_POLICY:
        return ContextEvidencePage.model_validate(supplied)
    return ContextEvidenceDetail.model_validate(supplied)


def merge_read_ranges(ranges: list[tuple[int, int]]) -> tuple[tuple[int, int], ...]:
    merged: list[tuple[int, int]] = []
    for start, end in sorted(ranges):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return tuple(merged)
