"""动态图终端路由的持久交接契约；交接不授予执行资格。"""

from typing import Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator

from opsswarm.investigation.models import StrictModel
from opsswarm.investigation.synthesis.abstention import InsufficientEvidence

TerminalDestination = Literal["await_human", "candidate_evaluation"]
TerminalHandoffVersion = Literal[
    "terminal-handoff-v1",
    "terminal-handoff-budget-v2",
    "terminal-handoff-synth-input-v3",
    "terminal-handoff-insufficient-v4",
]
INSUFFICIENT_EVIDENCE_HANDOFF = "terminal-handoff-insufficient-v4"
BUDGET_HANDOFF_VERSION: Literal["terminal-handoff-budget-v2"] = "terminal-handoff-budget-v2"
SYNTHESIS_INPUT_HANDOFF_VERSION: Literal["terminal-handoff-synth-input-v3"] = (
    "terminal-handoff-synth-input-v3"
)


class SynthesisInputRejection(StrictModel):
    """预留前超限交接保存的数值说明。"""

    input_bytes: int = Field(gt=0, le=262144, strict=True)
    estimated_input_tokens: int = Field(gt=0, le=262400, strict=True)
    input_token_capacity: int = Field(gt=0, le=262144, strict=True)
    largest_layer: Literal[
        "system_messages",
        "current_messages",
        "assistant_history",
        "tool_history",
        "output_schema",
        "tool_schema",
        "envelope",
    ]
    largest_layer_bytes: int = Field(gt=0, le=262144, strict=True)

    @model_validator(mode="after")
    def validate_estimate(self) -> Self:
        if (
            self.estimated_input_tokens != self.input_bytes + 256
            or self.estimated_input_tokens <= self.input_token_capacity
            or self.largest_layer_bytes > self.input_bytes
        ):
            raise ValueError("综合输入超限诊断与固定估算不一致")
        return self


class TerminalHandoffRecord(StrictModel):
    """来源路由与本次交接尝试分别保存，允许新租约复用旧路由。"""

    id: UUID
    investigation_run_id: UUID
    investigation_attempt_id: UUID
    source_review_route_id: UUID | None
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    version: TerminalHandoffVersion = "terminal-handoff-v1"
    destination: TerminalDestination
    created_at: AwareDatetime
    unreviewed_round_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
    unreviewed_hypothesis_id: UUID | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    synthesis_input_rejection: SynthesisInputRejection | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    insufficient_evidence: InsufficientEvidence | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def validate_source(self) -> Self:
        budget = self.version == BUDGET_HANDOFF_VERSION
        synthesis_rejected = self.version == SYNTHESIS_INPUT_HANDOFF_VERSION
        insufficient = self.version == INSUFFICIENT_EVIDENCE_HANDOFF
        if (
            insufficient != (self.insufficient_evidence is not None)
            or insufficient != (self.source_review_route_id is None)
            or (budget or synthesis_rejected or insufficient)
            != (self.unreviewed_round_id is not None)
            or budget != (self.unreviewed_hypothesis_id is not None)
            or synthesis_rejected != (self.synthesis_input_rejection is not None)
            or (
                (budget or synthesis_rejected or insufficient) and self.destination != "await_human"
            )
        ):
            raise ValueError("交接版本、来源与目标不一致")
        return self
