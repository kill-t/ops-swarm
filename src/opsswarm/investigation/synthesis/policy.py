"""开放假设引用范围的确定性校验。"""

from collections.abc import Collection
from typing import Literal

from opsswarm.investigation.synthesis.abstention import EvidenceAbstention
from opsswarm.investigation.synthesis.contracts import OpenHypothesisProposal
from opsswarm.investigation.tasks.errors import TaskFactConflict


class SynthesisEvidenceConflict(TaskFactConflict):
    """综合提案的证据引用越界，错误信息只包含固定说明。"""

    code: Literal["open_hypothesis_evidence_mismatch"]

    def __init__(self) -> None:
        super().__init__(
            "open_hypothesis_evidence_mismatch",
            "开放假设引用了目标轮次计划之外的证据",
        )


def validate_proposal_evidence(
    proposal: OpenHypothesisProposal, allowed_evidence_ids: Collection[str]
) -> None:
    """待审查关系也只能引用本轮实际提供给模型的证据。"""

    referenced = set(proposal.supporting_evidence_ids) | set(proposal.counter_evidence_ids)
    if not referenced.issubset(allowed_evidence_ids):
        raise SynthesisEvidenceConflict()


def validate_abstention_evidence(
    abstention: EvidenceAbstention, allowed_evidence_ids: Collection[str]
) -> None:
    """证据不足说明也只能引用进入本轮综合的材料。"""

    referenced = set(abstention.known_evidence_ids) | set(abstention.counter_evidence_ids)
    if not referenced.issubset(allowed_evidence_ids):
        raise SynthesisEvidenceConflict()
