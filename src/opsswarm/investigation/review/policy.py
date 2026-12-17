"""独立审查的证据闭包与开放假设来源约束。"""

from collections.abc import Collection
from typing import Literal

from opsswarm.investigation.review.contracts import HypothesisReviewProposal
from opsswarm.investigation.synthesis.contracts import OpenHypothesis
from opsswarm.investigation.tasks.errors import TaskFactConflict

_ReviewEvidenceCode = Literal[
    "hypothesis_review_support_mismatch", "hypothesis_review_evidence_mismatch"
]


class ReviewEvidenceConflict(TaskFactConflict):
    """已收到的审查提案引用越界，拒绝说明不包含证据内容。"""

    code: _ReviewEvidenceCode
    _messages: dict[_ReviewEvidenceCode, str] = {
        "hypothesis_review_support_mismatch": "独立审查接受了开放假设未引用的支持证据",
        "hypothesis_review_evidence_mismatch": "独立审查引用了当前轮次已选任务之外的证据",
    }

    def __init__(self, code: _ReviewEvidenceCode) -> None:
        super().__init__(code, self._messages[code])


def validate_review_evidence(
    proposal: HypothesisReviewProposal,
    hypothesis: OpenHypothesis,
    allowed_evidence_ids: Collection[str],
) -> None:
    """审查只能接受原假设的支持引用，并在本轮材料内标注反证。"""

    accepted = set(proposal.accepted_supporting_evidence_ids)
    if not accepted <= set(hypothesis.supporting_evidence_ids):
        raise ReviewEvidenceConflict("hypothesis_review_support_mismatch")
    referenced = accepted | set(proposal.counter_evidence_ids)
    if not referenced <= set(allowed_evidence_ids):
        raise ReviewEvidenceConflict("hypothesis_review_evidence_mismatch")
