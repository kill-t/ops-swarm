"""按原证据和模板重建历史回流候选评估。"""

from dataclasses import dataclass

from opsswarm.investigation.candidate.contracts import CandidateError
from opsswarm.investigation.candidate.evaluation import evaluate_candidate as evaluate_basis
from opsswarm.investigation.candidate.output import (
    CandidateEvaluation,
    CandidateModelResult,
    CandidateProposal,
)
from opsswarm.investigation.human_wait.contracts import HumanWaitEventRecord
from opsswarm.investigation.models import EvidenceObservation
from opsswarm.investigation.reinvestigation_candidate.context import validate_source
from opsswarm.investigation.reinvestigation_candidate.contracts import (
    ReflowCandidateError,
    ReflowCandidateSource,
)
from opsswarm.investigation.review.contracts import HypothesisReviewProposal


@dataclass(frozen=True)
class EvaluationBasis:
    service_name: str
    evidence: tuple[EvidenceObservation, ...]
    review: HypothesisReviewProposal
    human_inputs: tuple[HumanWaitEventRecord, ...]


def evaluate_candidate(
    source: ReflowCandidateSource, result: CandidateModelResult
) -> CandidateEvaluation:
    validate_source(source)
    material = next(m for m in source.review_source.materials if m.kind == "human_inputs")
    basis = EvaluationBasis(
        service_name=source.service_name,
        evidence=tuple(e for p in source.review_source.professionals for e in p.evidence.evidence),
        review=source.review_result.proposal,
        human_inputs=tuple(
            HumanWaitEventRecord.model_validate(e) for e in material.content["events"]
        ),
    )
    try:
        return evaluate_basis(basis, result)
    except CandidateError as error:
        raise ReflowCandidateError(error.code, str(error)) from error


def validate_proposal(source: ReflowCandidateSource, proposal: CandidateProposal) -> None:
    evaluate_candidate(source, CandidateModelResult(proposal=proposal))
