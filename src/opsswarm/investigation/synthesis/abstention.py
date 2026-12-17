"""现场综合的证据不足契约及交接信号。"""

from typing import Annotated, Final, Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from opsswarm.investigation.synthesis.contracts import EvidenceIds, OpenHypothesisProposal
from opsswarm.investigation.tasks.contracts import TaskModel

SYNTHESIS_OUTCOME_POLICY: Final = "synthesis-outcome-v1"
SYNTHESIS_OUTCOME_PROMPT: Final = "synthesis-outcome-prompt-v1"
GapItems = Annotated[
    tuple[Annotated[str, Field(min_length=1, max_length=500)], ...], Field(max_length=12)
]


class EvidenceAbstention(TaskModel):
    """材料不足时保留可验证引用和交给工程师核对的问题。"""

    known_evidence_ids: EvidenceIds = ()
    counter_evidence_ids: EvidenceIds = ()
    conflicts: GapItems = ()
    unresolved_questions: GapItems = Field(min_length=1)
    suggested_checks: GapItems = ()

    @model_validator(mode="after")
    def require_distinct_references(self) -> Self:
        references = self.known_evidence_ids + self.counter_evidence_ids
        if len(set(references)) != len(references):
            raise ValueError("证据不足说明的证据引用不能重复")
        return self


class SynthesisDecision(TaskModel):
    """支持充分时提交开放假设。证据不足、缺测或冲突未解时提交证据不足说明。"""

    hypothesis: OpenHypothesisProposal | None = None
    abstention: EvidenceAbstention | None = None

    @model_validator(mode="after")
    def require_one_outcome(self) -> Self:
        if (self.hypothesis is None) == (self.abstention is None):
            raise ValueError("综合必须选择开放假设或证据不足说明其中之一")
        return self


class SynthesisAbstentionResult(TaskModel):
    kind: Literal["model"] = "model"
    version: Literal["synthesis-abstention-result-v1"] = "synthesis-abstention-result-v1"
    abstention: EvidenceAbstention


class InsufficientEvidence(TaskModel):
    """本轮空快照或已结算的模型弃权，作为交接的直接来源。"""

    reason: Literal["empty_snapshot", "model_abstained"]
    source_call_id: UUID | None = None
    abstention: EvidenceAbstention | None = None

    @model_validator(mode="after")
    def require_source(self) -> Self:
        if self.reason == "empty_snapshot":
            if self.source_call_id is not None or self.abstention is not None:
                raise ValueError("空快照交接无需模型来源")
        elif self.source_call_id is None or self.abstention is None:
            raise ValueError("模型弃权交接须携带综合调用及证据不足说明")
        return self


class SynthesisNeedsHuman(Exception):
    """最高轮综合终止，外层 Worker 在原租约内持久交接。"""

    def __init__(self, round_id: UUID, source: InsufficientEvidence) -> None:
        super().__init__("当前轮证据不足，需要工程师接管")
        self.round_id, self.source = round_id, source
