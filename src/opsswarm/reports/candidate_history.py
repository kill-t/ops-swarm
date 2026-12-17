"""通过现行历史校验读取复盘所需的候选处置事实。"""

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from opsswarm.execution.release.queries import load_context, read_record
from opsswarm.execution.release.tables import CandidateReleaseRequestRow
from opsswarm.incidents.convergence.queries import read_convergence_sources
from opsswarm.incidents.convergence.tables import CandidateIncidentConvergenceRow
from opsswarm.incidents.models import IncidentStatus
from opsswarm.investigation.candidate.contracts import CandidateSource
from opsswarm.investigation.context.hashing import content_hash
from opsswarm.investigation.models import EvidenceRelation
from opsswarm.investigation.persistence.source_validation import source_validation_scope
from opsswarm.investigation.persistence.tables import InvestigationRunRow
from opsswarm.investigation.workflow_versions import LIVE_DYNAMIC_INVESTIGATION_GRAPH_VERSION
from opsswarm.reports.disposition import (
    CandidateDisposition,
    CandidateFactReference,
    CandidateReportEvidence,
)
from opsswarm.reports.errors import IncidentReportSourceInvalid
from opsswarm.reports.models import IncidentReportIncident


def _evidence(
    source: CandidateSource, plan_evidence_ids: tuple[str, ...]
) -> tuple[CandidateReportEvidence, ...]:
    observations = {item.evidence_id: item for item in source.evidence}
    relations = dict.fromkeys(plan_evidence_ids, EvidenceRelation.CONTEXT)
    relations.update(
        dict.fromkeys(source.review.accepted_supporting_evidence_ids, EvidenceRelation.SUPPORTS)
    )
    relations.update(dict.fromkeys(source.review.counter_evidence_ids, EvidenceRelation.REFUTES))
    if len(observations) != len(source.evidence) or relations.keys() - observations.keys():
        raise ValueError("现场复盘证据引用没有闭包")
    return tuple(
        CandidateReportEvidence(
            evidence_id=key,
            kind=observations[key].kind,
            content_sha256=content_hash(observations[key]),
            relation=relations[key],
        )
        for key in sorted(relations)
    )


async def load_candidate_disposition(
    session: AsyncSession, run: InvestigationRunRow, incident: IncidentReportIncident
) -> CandidateDisposition:
    """只接受与关闭事件相邻的成功收敛，重建原批准、操作与客观验证。"""

    def clock() -> datetime:
        return incident.closed_at

    try:
        row = await session.get(CandidateIncidentConvergenceRow, run.id)
        if (
            row is None
            or run.graph_version != LIVE_DYNAMIC_INVESTIGATION_GRAPH_VERSION
            or run.incident_id != incident.id
            or run.data_source_mode != "live"
        ):
            raise ValueError("现场调查缺少收敛历史")
        async with source_validation_scope(session, run.id):
            convergence, recovery, execution = await read_convergence_sources(session, run, row)
            if (
                convergence.outcome != "recovered"
                or convergence.after_status is not IncidentStatus.RESOLVED
                or convergence.after_version + 1 != incident.version
                or convergence.created_at != incident.resolved_at
                or not convergence.slot_released
                or execution.record is None
                or execution.result is None
                or execution.result.outcome != "applied_current"
                or recovery.record is None
                or recovery.result is None
                or recovery.result.outcome != "recovered"
                or recovery.result.attempt_id is None
            ):
                raise ValueError("关闭事故缺少同周期的成功执行与恢复")
            request = await session.get(CandidateReleaseRequestRow, execution.result.request_id)
            if request is None:
                raise ValueError("执行缺少原发布请求")
            context = await load_context(
                session, run, request.candidate_job_id, request.verification_version, clock=clock
            )
            await read_record(session, request, context)

        original = context.basis.original
        plan = original.plan
        decision = original.decision.record
        approval = context.approval
        verification = context.basis.verification
        samples = tuple(
            sample for sample in recovery.samples if sample.attempt_id == recovery.result.attempt_id
        )
        if decision is None or decision.outcome != "approved" or approval.outcome != "approved":
            raise ValueError("现场处置缺少精确的两次批准")
        return CandidateDisposition(
            hypothesis=original.source.hypothesis,
            review=original.source.review,
            evidence=_evidence(original.source, plan.content.evidence_ids),
            plan=CandidateFactReference(id=plan.id, content_sha256=plan.content_sha256),
            action_type=plan.content.plan.steps[0].action_type,
            plan_summary=plan.content.plan.summary,
            risk_level=plan.content.plan.risk_level,
            original_approval=CandidateFactReference(
                id=decision.id, content_sha256=decision.content_sha256
            ),
            verification=CandidateFactReference(
                id=verification.id, content_sha256=verification.content_sha256
            ),
            verification_version=verification.version,
            verification_approval=CandidateFactReference(
                id=approval.id, content_sha256=approval.content_sha256
            ),
            approved_by_id=approval.decided_by_id,
            approved_at=approval.created_at,
            execution=CandidateFactReference(
                id=execution.record.id, content_sha256=content_hash(execution.result)
            ),
            operation_id=execution.result.operation_id,
            executed_at=execution.result.created_at,
            recovery=CandidateFactReference(
                id=recovery.record.id, content_sha256=content_hash(recovery.result)
            ),
            samples=samples,
            convergence=convergence,
        )
    except (ValueError, AssertionError) as error:
        raise IncidentReportSourceInvalid(incident.id) from error
