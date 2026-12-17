"""按独立审查的已核验输入派生专业读取范围。"""

from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from opsswarm.investigation.budget.tables import CallReservationRow
from opsswarm.investigation.context.contracts import ContextManifest
from opsswarm.investigation.context.evidence_contracts import EvidenceId
from opsswarm.investigation.context.review_policy import REVIEW_CLAIM_CITATIONS
from opsswarm.investigation.errors import InvestigationRunNotFound
from opsswarm.investigation.models import EvidenceKind
from opsswarm.investigation.persistence.source_validation import source_validation_scope
from opsswarm.investigation.persistence.tables import InvestigationRunRow
from opsswarm.investigation.review.claim_citations import (
    ReviewClaimCitation,
    ReviewUse,
    read_claim_citations,
)
from opsswarm.investigation.review.persistence import validated_hypothesis_review
from opsswarm.investigation.review.tables import InvestigationHypothesisReviewRow
from opsswarm.investigation.tasks.contracts import TaskModel
from opsswarm.investigation.tasks.errors import TaskFactConflict
from opsswarm.investigation.working_summary.contracts import (
    EvidenceReadCoverage,
    TaskWorkingSummary,
    WorkingSummaryRecord,
)
from opsswarm.investigation.working_summary.tables import AgentTaskWorkingSummaryRow

ReadStatus = Literal["unread", "partial", "complete"]


class ReviewEvidenceRead(TaskModel):
    evidence_id: EvidenceId
    specialist: EvidenceKind
    read_status: ReadStatus
    page_coverage: EvidenceReadCoverage | None
    review_use: ReviewUse | None


class ReviewEvidenceReads(TaskModel):
    review_id: UUID
    round_number: int
    evidence: tuple[ReviewEvidenceRead, ...]
    claim_citations: tuple[ReviewClaimCitation, ...] = ()


async def load_review_evidence_reads(
    factory: async_sessionmaker[AsyncSession], run_id: UUID, review_id: UUID
) -> ReviewEvidenceReads:
    async with factory() as session:
        run = await session.get(InvestigationRunRow, run_id)
        if run is None:
            raise InvestigationRunNotFound(run_id)
        row = await session.scalar(
            select(InvestigationHypothesisReviewRow).where(
                InvestigationHypothesisReviewRow.id == review_id,
                InvestigationHypothesisReviewRow.investigation_run_id == run_id,
            )
        )
        if row is None:
            raise TaskFactConflict("hypothesis_review_not_found", "该运行中不存在指定审查")
        return await read_review_evidence(session, row)


async def read_review_evidence(
    session: AsyncSession, row: InvestigationHypothesisReviewRow
) -> ReviewEvidenceReads:
    run_id = row.investigation_run_id
    async with source_validation_scope(session, run_id):
        # 审查来源校验会重建输入，并从成功工具配对复核其中的工作摘要。
        record = await validated_hypothesis_review(session, row)
        source = await session.get(CallReservationRow, record.source_call_id)
        assert source is not None and source.context_manifest is not None
        manifest = ContextManifest.model_validate(source.context_manifest)
        materials = [item for item in manifest.materials if item.kind == "task_working_summary"]
        summaries = {
            item.task_id: WorkingSummaryRecord.model_validate(item, from_attributes=True)
            for item in await session.scalars(
                select(AgentTaskWorkingSummaryRow).where(
                    AgentTaskWorkingSummaryRow.investigation_run_id == run_id,
                    AgentTaskWorkingSummaryRow.task_id.in_(
                        [item.material_id for item in materials]
                    ),
                )
            )
        }
        evidence: list[ReviewEvidenceRead] = []
        citation_sources: dict[str, TaskWorkingSummary] = {}
        usage: dict[str, ReviewUse] = dict.fromkeys(
            record.review.accepted_supporting_evidence_ids, "support"
        )
        usage.update(dict.fromkeys(record.review.counter_evidence_ids, "counter"))
        for material in materials:
            persisted = summaries.get(material.material_id)
            if (
                persisted is None
                or persisted.version != material.version
                or persisted.content_sha256 != material.content_sha256
                or persisted.summary.read_evidence_ids != material.evidence_ids
            ):
                raise TaskFactConflict("review_read_summary_mismatch", "审查读取来源与清单不一致")
            summary = persisted.summary
            page_coverage = {item.evidence_id: item for item in summary.read_coverage or ()}
            for item in summary.evidence_catalog.entries:
                citation_sources[item.evidence_id] = summary
                coverage = page_coverage.get(item.evidence_id)
                status: ReadStatus = "unread"
                if item.evidence_id in summary.read_evidence_ids:
                    status = (
                        "partial" if coverage is not None and not coverage.complete else "complete"
                    )
                evidence.append(
                    ReviewEvidenceRead(
                        evidence_id=item.evidence_id,
                        specialist=summary.assignment.role,
                        read_status=status,
                        page_coverage=coverage,
                        review_use=usage.get(item.evidence_id),
                    )
                )
        return ReviewEvidenceReads(
            review_id=record.id,
            round_number=source.invocation_index + 1,
            evidence=tuple(evidence),
            claim_citations=(
                await read_claim_citations(
                    session, source, record.review.rationale, usage, citation_sources
                )
                if manifest.prompt_version == REVIEW_CLAIM_CITATIONS
                else ()
            ),
        )
