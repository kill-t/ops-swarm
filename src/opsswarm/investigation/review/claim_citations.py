"""核对显式审查出处与同一专业尝试的成功读取范围。"""

import json
import re
from collections import defaultdict
from collections.abc import Iterator
from itertools import islice
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from opsswarm.investigation.budget.tables import CallReservationRow
from opsswarm.investigation.context.evidence_contracts import EvidenceId
from opsswarm.investigation.context.evidence_pages import (
    ContextEvidencePage,
    merge_read_ranges,
    parse_evidence_result,
)
from opsswarm.investigation.loop.contracts import LoopToolResult
from opsswarm.investigation.tasks.contracts import TaskModel
from opsswarm.investigation.working_summary.contracts import TaskWorkingSummary
from opsswarm.investigation.working_summary.hashing import canonical_json_bytes

ReviewUse = Literal["support", "counter"]
ReceiptStatus = Literal["covered", "outside_read", "excerpt_unverified"]
ReadSpan = tuple[int, int, UUID]
_CITATION = re.compile(r"([^【】]+?)\s*【证据:([a-z0-9][a-z0-9-]{0,99})｜([^【】]{4,120})】")
_CITATION_LINE_BREAK = re.compile(r"\r?\n|(?<=】)\\n")


class ReviewClaimCitation(TaskModel):
    statement: str
    evidence_id: EvidenceId
    review_use: ReviewUse
    receipt_status: ReceiptStatus
    read_call_ids: tuple[UUID, ...] = ()


def citation_lines(rationale: str) -> Iterator[tuple[str, str, str]]:
    # 模型可能返回转义后的换行，只有完整的上一条标记结束才把它当作分隔符。
    for line in _CITATION_LINE_BREAK.split(rationale):
        match = _CITATION.fullmatch(line.strip())
        if match is not None:
            yield match[1], match[2], match[3]


def match_excerpt(
    attributes: bytes, excerpt: str, spans: list[ReadSpan]
) -> tuple[ReceiptStatus, tuple[UUID, ...]]:
    # 摘录可来自字符串值或直接引用属性 JSON，两个表示合计只允许定位到同一处。
    locations = set()
    for needle in {excerpt.encode("utf-8"), canonical_json_bytes(excerpt)[1:-1]}:
        start = attributes.find(needle)
        if start < 0:
            continue
        if attributes.find(needle, start + 1) >= 0:
            return "excerpt_unverified", ()
        locations.add((start, start + len(needle)))
    if len(locations) != 1:
        return "excerpt_unverified", ()
    ((start, end),) = locations
    overlaps = [
        (left, right, call_id) for left, right, call_id in spans if left < end and right > start
    ]
    if any(
        left <= start and end <= right
        for left, right in merge_read_ranges([(left, right) for left, right, _ in overlaps])
    ):
        return "covered", tuple(call_id for _, _, call_id in overlaps)
    return "outside_read", ()


async def read_claim_citations(
    session: AsyncSession,
    review_call: CallReservationRow,
    rationale: str,
    usage: dict[str, ReviewUse],
    summaries: dict[str, TaskWorkingSummary],
) -> tuple[ReviewClaimCitation, ...]:
    citations = tuple(
        islice(
            (
                (statement, evidence_id, excerpt)
                for statement, evidence_id, excerpt in citation_lines(rationale)
                if evidence_id in usage and evidence_id in summaries
            ),
            3,
        )
    )
    if not citations:
        return ()

    # 调用方已重建审查输入和工作摘要。本策略保留完整审查证据，专业是否读过由原回执决定。
    assert review_call.model_input is not None
    body = json.loads(review_call.model_input["messages"][1]["content"])
    evidence = {item["evidence_id"]: item["attributes"] for item in body["evidence"]}
    relevant = {evidence_id: summaries[evidence_id] for _, evidence_id, _ in citations}
    spans = await _successful_read_spans(
        session, review_call.investigation_run_id, relevant, evidence
    )
    results = []
    for statement, evidence_id, excerpt in citations:
        status, call_ids = match_excerpt(
            canonical_json_bytes(evidence[evidence_id]), excerpt, spans[evidence_id]
        )
        results.append(
            ReviewClaimCitation(
                statement=statement,
                evidence_id=evidence_id,
                review_use=usage[evidence_id],
                receipt_status=status,
                read_call_ids=call_ids,
            )
        )
    return tuple(results)


async def _successful_read_spans(
    session: AsyncSession,
    run_id: UUID,
    sources: dict[str, TaskWorkingSummary],
    evidence: dict[str, object],
) -> dict[str, list[ReadSpan]]:
    read_ids: set[UUID] = set()
    for evidence_id, summary in sources.items():
        if evidence_id not in summary.read_evidence_ids:
            continue
        final = next(call for call in summary.calls if call.call_id == summary.source_call_id)
        read_ids.update(
            call.call_id
            for call in summary.calls
            if call.kind == "tool"
            and call.operation == f"read_{summary.assignment.role.value}_evidence"
            and call.status == "succeeded"
            and call.attempt_id == summary.attempt_id
            and call.sequence < final.sequence
        )
    spans: dict[str, list[ReadSpan]] = defaultdict(list)
    if not read_ids:
        return spans
    calls = await session.scalars(
        select(CallReservationRow)
        .where(
            CallReservationRow.id.in_(read_ids),
            CallReservationRow.investigation_run_id == run_id,
            CallReservationRow.status == "succeeded",
        )
        .order_by(CallReservationRow.sequence)
    )
    for call in calls:
        detail = parse_evidence_result(
            LoopToolResult.model_validate(call.call_result).message.content
        )
        evidence_id = detail.evidence.evidence_id
        owner = sources.get(evidence_id)
        if (
            owner is None
            or evidence_id not in owner.read_evidence_ids
            or call.task_id != owner.task_id
            or call.task_attempt_id != owner.attempt_id
            or detail.snapshot_sha256 != owner.evidence_catalog.snapshot_sha256
        ):
            continue
        if isinstance(detail, ContextEvidencePage):
            start = detail.page.offset
            end = detail.page.next_offset or detail.page.total_bytes
        else:
            start, end = 0, len(canonical_json_bytes(evidence[evidence_id]))
        spans[evidence_id].append((start, end, call.id))
    return spans
