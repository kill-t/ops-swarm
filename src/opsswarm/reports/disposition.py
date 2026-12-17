"""现场复盘冻结的候选处置事实和原始引用。"""

from typing import Self
from uuid import UUID

from pydantic import Field, model_validator

from opsswarm.incidents.convergence.contracts import ConvergenceRecord
from opsswarm.investigation.models import EvidenceKind, EvidenceRelation
from opsswarm.investigation.review.contracts import HypothesisReviewProposal
from opsswarm.investigation.synthesis.contracts import OpenHypothesisRecord
from opsswarm.planning.models import ActionType, RiskLevel
from opsswarm.verification.candidate.contracts import (
    Hash,
    RecoveryModel,
    RecoverySampleRecord,
    UtcTime,
)


class CandidateFactReference(RecoveryModel):
    id: UUID
    content_sha256: Hash


class CandidateReportEvidence(RecoveryModel):
    evidence_id: str = Field(min_length=1, max_length=100)
    kind: EvidenceKind
    content_sha256: Hash
    relation: EvidenceRelation


class CandidateDisposition(RecoveryModel):
    """绑定原审批和执行结果，保留同一恢复尝试的成功样本。"""

    hypothesis: OpenHypothesisRecord
    review: HypothesisReviewProposal
    evidence: tuple[CandidateReportEvidence, ...] = Field(min_length=1, max_length=100)
    plan: CandidateFactReference
    action_type: ActionType
    plan_summary: str
    risk_level: RiskLevel
    original_approval: CandidateFactReference
    verification: CandidateFactReference
    verification_version: int = Field(ge=1, le=8)
    verification_approval: CandidateFactReference
    approved_by_id: str
    approved_at: UtcTime
    execution: CandidateFactReference
    operation_id: UUID
    executed_at: UtcTime
    recovery: CandidateFactReference
    samples: tuple[RecoverySampleRecord, ...] = Field(min_length=3, max_length=3)
    convergence: ConvergenceRecord

    @model_validator(mode="after")
    def validate_references(self) -> Self:
        if (
            self.execution.id != self.recovery.id
            or tuple(sample.sequence for sample in self.samples) != (1, 2, 3)
            or len({sample.attempt_id for sample in self.samples}) != 1
            or any(
                sample.job_id != self.recovery.id
                or sample.observation is None
                or sample.observation.value != 0
                for sample in self.samples
            )
        ):
            raise ValueError("现场复盘必须引用同一次恢复验证的三个健康样本")
        evidence = {item.evidence_id: item.relation for item in self.evidence}
        supports = {
            key for key, relation in evidence.items() if relation is EvidenceRelation.SUPPORTS
        }
        refutes = {
            key for key, relation in evidence.items() if relation is EvidenceRelation.REFUTES
        }
        if (
            len(evidence) != len(self.evidence)
            or supports != set(self.review.accepted_supporting_evidence_ids)
            or refutes != set(self.review.counter_evidence_ids)
        ):
            raise ValueError("现场复盘证据关系与原独立审查不一致")
        return self
